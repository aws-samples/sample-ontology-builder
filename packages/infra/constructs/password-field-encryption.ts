import path from 'node:path';
import { CfnResource, CustomResource, Duration, RemovalPolicy } from 'aws-cdk-lib';
import { PublicKey } from 'aws-cdk-lib/aws-cloudfront';
import { AnyPrincipal, Effect, PolicyStatement } from 'aws-cdk-lib/aws-iam';
import { Key, KeySpec, KeyUsage } from 'aws-cdk-lib/aws-kms';
import { Code, Function as LambdaFunction, Runtime } from 'aws-cdk-lib/aws-lambda';
import { Provider } from 'aws-cdk-lib/custom-resources';
import { Construct } from 'constructs';

/** The path whose requests carry a new DB user's password: the connection start form. */
export const PASSWORD_PATH = '/api/projects/*/connections/start';
/** The form field CloudFront encrypts (the API's StartForm.password). */
export const PASSWORD_FIELD = 'password';
/** The profile's provider ID: the provisioner names it to decrypt (connection_password.py). */
export const PASSWORD_PROVIDER = 'knoria-connections';

export interface PasswordFieldEncryptionProps {
  /** The install's prefix (knoria-<id>-conn): CloudFront's names are the account's. */
  readonly prefix: string;
  readonly repoRoot: string;
  /**
   * The key generations kept (each a KMS key, its CloudFront public key and profile), and
   * the one CloudFront encrypts with. More than one only while a key is replaced
   * (docs/operations/security.md): the provisioner reads every one kept.
   */
  readonly generations?: string[];
  readonly activeGeneration?: string;
}

/**
 * CloudFront field-level encryption of a new DB user's password (PSM CFR7): on the one
 * path that carries it (PASSWORD_PATH, a form), CloudFront encrypts the `password` field
 * at the edge with the public half of a KMS key (RSA 2048), so the API, the requests on
 * the way and every log hold only ciphertext. The private half never leaves KMS; each
 * key's policy denies its decrypt to every principal but the provisioner's role
 * (decryptsFor), which writes the secret as before.
 *
 * The public key is read from KMS at deploy (GetPublicKey, assets/kms-public-key) into
 * CloudFront's PublicKey: no key material is in the repository, the template or an output.
 * Any other content type on the path is refused at the edge, as is a profile asked for by
 * query argument; the provisioner refuses a value it cannot decrypt.
 */
export class PasswordFieldEncryption extends Construct {
  /** The configuration's ID, for the cache behavior of PASSWORD_PATH. */
  readonly configId: string;
  /** Each generation's KMS key, by its CloudFront public key's name (what the message says). */
  readonly keys: Record<string, Key> = {};

  constructor(scope: Construct, id: string, props: PasswordFieldEncryptionProps) {
    super(scope, id);
    const generations = props.generations ?? ['1'];
    const active = props.activeGeneration ?? '1';
    if (
      !generations.includes(active) ||
      generations.some((generation) => !/^[A-Za-z0-9-]{1,24}$/.test(generation))
    )
      throw new Error('Password key generations must include the active generation.');

    // GetPublicKey at deploy, the public half as PEM (CloudFront's form of it).
    const reader = new LambdaFunction(this, 'PublicKeyFunction', {
      runtime: Runtime.PYTHON_3_14,
      handler: 'index.handler',
      code: Code.fromAsset(path.join(props.repoRoot, 'packages/infra/assets/kms-public-key')),
      timeout: Duration.seconds(20),
      memorySize: 128,
      description: 'Deployment-only: a KMS public key as PEM for CloudFront; no private material',
    });
    const provider = new Provider(this, 'PublicKeyProvider', { onEventHandler: reader });

    const profiles: Record<string, CfnResource> = {};
    for (const generation of new Set(generations)) {
      const name = `${props.prefix}-password-${generation}`;
      // Asymmetric: KMS rotates none, a generation replaces it. Deleted with its generation
      // after KMS's waiting period: a ciphertext lives one request, nothing to keep it for.
      const key = new Key(this, `Key${generation}`, {
        description: `Knoria: decrypts the DB user password CloudFront encrypts (${name})`,
        keySpec: KeySpec.RSA_2048,
        keyUsage: KeyUsage.ENCRYPT_DECRYPT,
        enableKeyRotation: false,
        removalPolicy: RemovalPolicy.DESTROY,
      });
      const pem = new CustomResource(this, `PublicKeyPem${generation}`, {
        serviceToken: provider.serviceToken,
        properties: { KeyArn: key.keyArn },
      });
      const publicKey = new PublicKey(this, `PublicKey${generation}`, {
        publicKeyName: name,
        encodedKey: pem.getAttString('Pem'),
        comment: 'Knoria: encrypts the new DB user password field (its KMS key decrypts)',
      });
      profiles[generation] = new CfnResource(this, `Profile${generation}`, {
        type: 'AWS::CloudFront::FieldLevelEncryptionProfile',
        properties: {
          FieldLevelEncryptionProfileConfig: {
            Name: name,
            CallerReference: name,
            Comment: 'Knoria: the new DB user password field of the connection start form',
            EncryptionEntities: [
              {
                PublicKeyId: publicKey.publicKeyId,
                ProviderId: PASSWORD_PROVIDER,
                FieldPatterns: [PASSWORD_FIELD],
              },
            ],
          },
        },
      });
      this.keys[name] = key;
    }
    reader.addToRolePolicy(
      new PolicyStatement({
        actions: ['kms:GetPublicKey'],
        resources: Object.values(this.keys).map((key) => key.keyArn),
      }),
    );

    // A form's password field encrypted with the active generation's key; any other content
    // type, or a profile named by query argument, refused at the edge (not forwarded clear).
    const config = new CfnResource(this, 'Config', {
      type: 'AWS::CloudFront::FieldLevelEncryptionConfig',
      properties: {
        CallerReference: `${props.prefix}-password`,
        Comment: 'Knoria: the connection start form, its new DB user password field',
        ContentTypeProfileConfig: {
          ForwardWhenContentTypeIsUnknown: false,
          ContentTypeProfiles: [
            {
              ContentType: 'application/x-www-form-urlencoded',
              Format: 'URLEncoded',
              ProfileId: profiles[active].getAtt('Id').toString(),
            },
          ],
        },
        QueryArgProfileConfig: {
          ForwardWhenQueryArgProfileIsUnknown: false,
          QueryArgProfiles: [],
        },
      },
    });
    this.configId = config.getAtt('Id').toString();
  }

  /**
   * `fn` decrypts with the keys, and no other principal may: each key's policy denies its
   * decrypt (and a re-encryption, a decrypt by another name) to every principal but `fn`'s
   * role, whatever IAM grants them. `fn` is told the keys by the names CloudFront writes.
   */
  decryptsFor(fn: LambdaFunction): void {
    const role = fn.role!;
    for (const key of Object.values(this.keys)) {
      key.addToResourcePolicy(
        new PolicyStatement({
          effect: Effect.DENY,
          principals: [new AnyPrincipal()],
          actions: ['kms:Decrypt', 'kms:ReEncrypt*'],
          resources: ['*'],
          conditions: { ArnNotEquals: { 'aws:PrincipalArn': role.roleArn } },
        }),
      );
    }
    role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['kms:Decrypt'],
        resources: Object.values(this.keys).map((key) => key.keyArn),
        conditions: { StringEquals: { 'kms:EncryptionAlgorithm': 'RSAES_OAEP_SHA_256' } },
      }),
    );
    fn.addEnvironment('KNORIA_PASSWORD_PROVIDER', PASSWORD_PROVIDER);
    fn.addEnvironment(
      'KNORIA_PASSWORD_KEYS',
      Object.entries(this.keys)
        .map(([name, key]) => `${name}=${key.keyArn}`)
        .join(','),
    );
  }
}
