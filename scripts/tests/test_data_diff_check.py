import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from data_diff_check import problems  # noqa: E402

HEAD = """start: Building Knoria-Data Template
success: Built Knoria-Data Template
Hold on while we create a read-only change set to get a diff with accurate replacement information

Stack Knoria-Data (aws://111122223333/ap-northeast-2)
"""
TAIL = """


✨  Number of stacks with differences: 1
"""

LIFECYCLE_ONLY = (
    HEAD
    + """Resources
[~] AWS::S3::Bucket Datalake Datalake0000AAAA
 └─ [~] LifecycleConfiguration
     └─ [~] .Rules:
         └─ @@ -1,6 +1,9 @@
            [ ] [
            [ ]   {
            [-]     "ExpirationInDays": 5,
            [+]     "ExpirationInDays": 7,
            [+]     "NoncurrentVersionExpiration": {
            [+]       "NoncurrentDays": 30
            [+]     },
            [ ]     "Prefix": "uploads/",
            [ ]     "Status": "Enabled"
            [ ]   }
"""
    + TAIL
)

REMOVAL = (
    HEAD
    + """Resources
[-] AWS::S3::Bucket Documents Documents0000BBBB orphan
"""
    + TAIL
)

REPLACEMENT = (
    HEAD
    + """Resources
[~] AWS::DynamoDB::GlobalTable Table Table0000CCCC replace
 └─ [~] KeySchema (requires replacement)
     └─ @@ -1,4 +1,4 @@
"""
    + TAIL
)


def test_a_diff_changing_only_the_data_lakes_lifecycle_rules_passes():
    assert problems(LIFECYCLE_ONLY) == []
    colored = LIFECYCLE_ONLY.replace("[~] AWS::S3", "\x1b[33m[~]\x1b[39m AWS::S3")
    assert problems(colored) == []
    assert problems(HEAD + "There were no differences\n") == []


def test_a_removed_resource_is_refused():
    assert problems(REMOVAL) == ["a resource is removed: AWS::S3::Bucket Documents"]


def test_a_replaced_resource_is_refused():
    assert problems(REPLACEMENT) == [
        "a resource is or may be replaced",
        "a change outside the data lake bucket: [~] AWS::DynamoDB::GlobalTable Table",
    ]
    may = LIFECYCLE_ONLY.replace("LifecycleConfiguration", "BucketName (may be replaced)")
    assert "a resource is or may be replaced" in problems(may)
    marked = LIFECYCLE_ONLY.replace("Datalake0000AAAA", "Datalake0000AAAA replace")
    assert problems(marked) == ["a resource is or may be replaced"]


def test_any_other_change_to_the_data_lake_or_the_stack_is_refused():
    versioning = LIFECYCLE_ONLY.replace(
        " └─ [~] LifecycleConfiguration",
        " ├─ [~] LifecycleConfiguration\n └─ [-] VersioningConfiguration",
    )
    assert problems(versioning) == ["a change to the data lake bucket's VersioningConfiguration"]
    other = LIFECYCLE_ONLY.replace(
        "Resources\n",
        "IAM Statement Changes\n┌───\nResources\n"
        "[+] AWS::S3::BucketPolicy Artifacts/Policy ArtifactsPolicy0000DDDD\n",
    )
    # A new policy of an existing bucket changes its access: refused.
    assert problems(other) == [
        "a resource added to an existing one: AWS::S3::BucketPolicy Artifacts/Policy"
    ]
    assert problems("Error: something failed") == ["no diff of Knoria-Data in the output"]


ADDITION = (
    HEAD
    + """IAM Statement Changes
┌───┬─────────────────┬────────┬────────┬───────────┬──────────────────────────────────┐
│   │ Resource        │ Effect │ Action │ Principal │ Condition                        │
├───┼─────────────────┼────────┼────────┼───────────┼──────────────────────────────────┤
│ + │ ${Copies.Arn}   │ Deny   │ s3:*   │ AWS:*     │ "Bool": {                        │
│   │ ${Copies.Arn}/* │        │        │           │   "aws:SecureTransport": "false" │
│   │                 │        │        │           │ }                                │
└───┴─────────────────┴────────┴────────┴───────────┴──────────────────────────────────┘
(NOTE: There may be security-related changes not in this list. See https://github.com/aws/aws-cdk/issues/1299)
Resources
[+] AWS::S3::Bucket Copies Copies0000EEEE
[+] AWS::S3::BucketPolicy Copies/Policy CopiesPolicy0000FFFF
Outputs
[+] Output Exports/Output{"Ref":"Copies0000EEEE"} ExportsOutputRefCopies: {"Value":"x"}
"""
    + TAIL
)


def test_a_new_resource_with_its_policy_and_outputs_is_no_change_to_what_is_there():
    """A new bucket, its own policy (its statements in the IAM table, each an addition),
    and its exports: added, nothing there changed."""
    assert problems(ADDITION) == []


def test_an_addition_beside_a_change_to_what_is_there_is_refused():
    lake_policy = ADDITION.replace(
        "Outputs\n",
        "[~] AWS::S3::BucketPolicy Datalake/Policy DatalakePolicy0000AAAB\n"
        " └─ [~] PolicyDocument\nOutputs\n",
    )
    assert problems(lake_policy) == [
        "a change outside the data lake bucket: [~] AWS::S3::BucketPolicy Datalake/Policy"
    ]
    removed_statement = ADDITION.replace("│ + │ ${Copies.Arn}   │", "│ - │ ${Copies.Arn}   │")
    assert problems(removed_statement) == [
        "a statement removed or changed in IAM Statement Changes"
    ]
    changed_output = ADDITION.replace("[+] Output", "[~] Output")
    assert problems(changed_output)[0].startswith("an existing output changed")
    replaced = ADDITION.replace(
        "[+] AWS::S3::Bucket Copies Copies0000EEEE",
        "[~] AWS::S3::Bucket Datalake Datalake0000AAAA replace",
    )
    assert "a resource is or may be replaced" in problems(replaced)
    assert problems(ADDITION + REMOVAL.removeprefix(HEAD)) == [
        "a resource is removed: AWS::S3::Bucket Documents"
    ]
