import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App, Stack } from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';
import { Code, Function as Lambda, Runtime } from 'aws-cdk-lib/aws-lambda';
import { expect, test } from 'vitest';
import {
  PASSWORD_FIELD,
  PASSWORD_PROVIDER,
  PasswordFieldEncryption,
} from '../constructs/password-field-encryption.js';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');

type Resource = { Type: string; Properties: Record<string, any>; DeletionPolicy?: string };

function made(generations?: string[], activeGeneration?: string) {
  const app = new App({ context: { 'aws:cdk:bundling-stacks': [] } });
  const stack = new Stack(app, 'Fle', {
    env: { account: '123456789012', region: 'ap-northeast-2' },
  });
  const encryption = new PasswordFieldEncryption(stack, 'PasswordEncryption', {
    prefix: 'knoria-apne2-conn',
    repoRoot,
    generations,
    activeGeneration,
  });
  const provisioner = new Lambda(stack, 'Provisioner', {
    runtime: Runtime.PYTHON_3_14,
    handler: 'provisioner.handler',
    code: Code.fromInline('def handler(event, context): pass'),
  });
  encryption.decryptsFor(provisioner);
  const resources = Template.fromStack(stack).toJSON().Resources as Record<string, Resource>;
  const of = (type: string) => Object.entries(resources).filter(([, r]) => r.Type === type);
  const fn = (handler: string) =>
    of('AWS::Lambda::Function').find(([, r]) => r.Properties.Handler === handler)![1];
  const roleOf = (handler: string) => fn(handler).Properties.Role['Fn::GetAtt'][0] as string;
  const grants = (role: string) =>
    of('AWS::IAM::Policy')
      .filter(([, p]) => JSON.stringify(p.Properties.Roles) === JSON.stringify([{ Ref: role }]))
      .flatMap(([, p]) => p.Properties.PolicyDocument.Statement as { Action: string | string[] }[]);
  return { resources, of, fn, roleOf, grants };
}

test('a key generation: a KMS RSA 2048 key, its public half read at deploy into CloudFront, a profile of the password field', () => {
  const { resources, of, roleOf, grants } = made();
  const [[keyId, key]] = of('AWS::KMS::Key');
  expect(key.Properties).toMatchObject({
    KeySpec: 'RSA_2048',
    KeyUsage: 'ENCRYPT_DECRYPT',
    EnableKeyRotation: false,
  });
  // A ciphertext lives one request: the key goes with its generation (after KMS's waiting period).
  expect(key.DeletionPolicy).toBe('Delete');

  // GetPublicKey at deploy, by a function allowed that alone, on that key alone.
  const [[pemId, pem]] = of('AWS::CloudFormation::CustomResource');
  expect(pem.Properties.KeyArn).toEqual({ 'Fn::GetAtt': [keyId, 'Arn'] });
  expect(grants(roleOf('index.handler'))).toEqual([
    { Action: 'kms:GetPublicKey', Effect: 'Allow', Resource: { 'Fn::GetAtt': [keyId, 'Arn'] } },
  ]);

  const [[publicKeyId, publicKey]] = of('AWS::CloudFront::PublicKey');
  expect(publicKey.Properties.PublicKeyConfig).toMatchObject({
    Name: 'knoria-apne2-conn-password-1',
    EncodedKey: { 'Fn::GetAtt': [pemId, 'Pem'] },
  });
  const [[profileId, profile]] = of('AWS::CloudFront::FieldLevelEncryptionProfile');
  expect(profile.Properties.FieldLevelEncryptionProfileConfig).toMatchObject({
    Name: 'knoria-apne2-conn-password-1',
    EncryptionEntities: [
      {
        PublicKeyId: { Ref: publicKeyId },
        ProviderId: PASSWORD_PROVIDER,
        FieldPatterns: [PASSWORD_FIELD],
      },
    ],
  });
  // A form's password field encrypted; any other content type, or a profile asked for by
  // query argument, refused at the edge rather than forwarded unencrypted.
  const [[, config]] = of('AWS::CloudFront::FieldLevelEncryptionConfig');
  expect(config.Properties).toMatchObject({
    CallerReference: 'knoria-apne2-conn-password',
    ContentTypeProfileConfig: {
      ForwardWhenContentTypeIsUnknown: false,
      ContentTypeProfiles: [
        {
          ContentType: 'application/x-www-form-urlencoded',
          Format: 'URLEncoded',
          ProfileId: { 'Fn::GetAtt': [profileId, 'Id'] },
        },
      ],
    },
    QueryArgProfileConfig: { ForwardWhenQueryArgProfileIsUnknown: false, QueryArgProfiles: [] },
  });
  // No key material in the template: the public half is read at deploy, the private never.
  expect(JSON.stringify(resources)).not.toMatch(/BEGIN (RSA )?(PUBLIC|PRIVATE) KEY/);
  // A stack synthesized whole: seconds alone, past vitest's 5 s default on CI's shared
  // runner (this file's first took 9.8 s there, 2026-12-11), as stacks.test.ts's synthesis is.
}, 60_000);

test('only the provisioner decrypts: each key denies it to every other principal, whatever IAM grants them', () => {
  const { of, fn, roleOf, grants } = made();
  const provisioner = roleOf('provisioner.handler');
  const [[keyId, key]] = of('AWS::KMS::Key');
  expect(
    key.Properties.KeyPolicy.Statement.filter((s: { Effect: string }) => s.Effect === 'Deny'),
  ).toEqual([
    {
      Effect: 'Deny',
      Principal: { AWS: '*' },
      Action: ['kms:Decrypt', 'kms:ReEncrypt*'],
      Resource: '*',
      Condition: { ArnNotEquals: { 'aws:PrincipalArn': { 'Fn::GetAtt': [provisioner, 'Arn'] } } },
    },
  ]);
  // IAM grants decrypt to the provisioner alone, with the algorithm CloudFront wraps by.
  const decrypting = of('AWS::IAM::Policy').filter(([, p]) =>
    JSON.stringify(p.Properties.PolicyDocument).includes('kms:Decrypt'),
  );
  expect(decrypting.map(([, p]) => p.Properties.Roles)).toEqual([[{ Ref: provisioner }]]);
  expect(grants(provisioner)).toEqual([
    {
      Action: 'kms:Decrypt',
      Effect: 'Allow',
      Resource: { 'Fn::GetAtt': [keyId, 'Arn'] },
      Condition: { StringEquals: { 'kms:EncryptionAlgorithm': 'RSAES_OAEP_SHA_256' } },
    },
  ]);
  // Told the keys by the names CloudFront writes in the message.
  expect(fn('provisioner.handler').Properties.Environment.Variables).toEqual({
    KNORIA_PASSWORD_PROVIDER: PASSWORD_PROVIDER,
    KNORIA_PASSWORD_KEYS: {
      'Fn::Join': ['', ['knoria-apne2-conn-password-1=', { 'Fn::GetAtt': [keyId, 'Arn'] }]],
    },
  });
}, 60_000);

test('replacing a key: both generations kept, CloudFront encrypts with the active one, the provisioner reads both', () => {
  const { of, fn, roleOf } = made(['1', '2'], '2');
  const keys = of('AWS::KMS::Key');
  expect(keys).toHaveLength(2);
  expect(
    of('AWS::CloudFront::PublicKey').map(([, k]) => k.Properties.PublicKeyConfig.Name),
  ).toEqual(['knoria-apne2-conn-password-1', 'knoria-apne2-conn-password-2']);
  const profiles = Object.fromEntries(
    of('AWS::CloudFront::FieldLevelEncryptionProfile').map(([id, p]) => [
      p.Properties.FieldLevelEncryptionProfileConfig.Name,
      id,
    ]),
  );
  const [[, config]] = of('AWS::CloudFront::FieldLevelEncryptionConfig');
  expect(config.Properties.ContentTypeProfileConfig.ContentTypeProfiles).toHaveLength(1);
  expect(config.Properties.ContentTypeProfileConfig.ContentTypeProfiles[0].ProfileId).toEqual({
    'Fn::GetAtt': [profiles['knoria-apne2-conn-password-2'], 'Id'],
  });
  const told = JSON.stringify(
    fn('provisioner.handler').Properties.Environment.Variables.KNORIA_PASSWORD_KEYS,
  );
  expect(told).toContain('knoria-apne2-conn-password-1=');
  expect(told).toContain(',knoria-apne2-conn-password-2=');
  const provisioner = roleOf('provisioner.handler');
  for (const [, key] of keys)
    expect(JSON.stringify(key.Properties.KeyPolicy)).toContain(
      JSON.stringify({
        ArnNotEquals: { 'aws:PrincipalArn': { 'Fn::GetAtt': [provisioner, 'Arn'] } },
      }),
    );
}, 60_000);

test('the active generation must be one kept, each a plain name', () => {
  expect(() => made(['1'], '2')).toThrow(/active generation/);
  expect(() => made(['1', 'two words'], '1')).toThrow(/active generation/);
});
