"""Validación local de los documentos IAM operativos de E3-055/E3-056."""

from __future__ import annotations

import json
from fnmatch import fnmatchcase
from pathlib import Path
import unittest

from aws_cdk.assertions import Template

from app import build_app


ROOT = Path(__file__).resolve().parents[1]
IAM_DIR = ROOT / "iam"
ACCOUNT = "521294961974"
REGION = "us-east-2"
STACK_ARN = f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/EnergySharkProd-Sagas/*"
BOOTSTRAP_STACK_ARN = (
    f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/CDKToolkit/*"
)
BOOTSTRAP_VERSION_PARAMETER_ARN = (
    f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/cdk-bootstrap/hnb659fds/version"
)
PRODUCTION_VPC_ARN = (
    f"arn:aws:ec2:{REGION}:{ACCOUNT}:vpc/vpc-0e7ee77fd065bea62"
)
SECURITY_GROUP_ARN = f"arn:aws:ec2:{REGION}:{ACCOUNT}:security-group/*"
SAMPLE_SECURITY_GROUP_ARN = SECURITY_GROUP_ARN.removesuffix("*") + "sg-0123456789"
SAMPLE_LAMBDA_ARN = (
    f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:EnergySharkProd-Sagas-Test"
)
SAMPLE_ROLE_ARN = f"arn:aws:iam::{ACCOUNT}:role/EnergySharkProd-Sagas-Test"
SAMPLE_PROFILE_ARN = (
    f"arn:aws:iam::{ACCOUNT}:instance-profile/EnergySharkProd-Sagas-Test"
)
SAMPLE_STATE_MACHINE_ARN = (
    f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:EnergySharkProd-Sagas-Test"
)
PRODUCTION_STATE_MACHINE_ARNS = {
    "SellerStateMachine": (
        f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:"
        "EnergySharkProd-Sagas-Seller"
    ),
    "BuyerStateMachine": (
        f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:"
        "EnergySharkProd-Sagas-Buyer"
    ),
}
REQUIRED_TAGS = {
    "Project": "EnergyShark",
    "Environment": "prod",
    "ManagedBy": "AWS-CDK",
}

FILES = {
    "bootstrap": "EnergySharkCdkBootstrapOperator-us-east-2.json",
    "execution": "EnergySharkSagasCfnExecution-us-east-2.json",
    "boundary": "EnergySharkCdkBootstrapBoundary-us-east-2.json",
    "caller": "EnergySharkCdkDeployCaller-us-east-2.json",
}

EXPECTED_PUBLISHING_ACTIONS = {
    "ecr:BatchCheckLayerAvailability",
    "ecr:BatchGetImage",
    "ecr:CompleteLayerUpload",
    "ecr:DescribeImages",
    "ecr:DescribeRepositories",
    "ecr:GetAuthorizationToken",
    "ecr:GetDownloadUrlForLayer",
    "ecr:InitiateLayerUpload",
    "ecr:PutImage",
    "ecr:UploadLayerPart",
    "s3:AbortMultipartUpload",
    "s3:DeleteObject",
    "s3:DeleteObjectVersion",
    "s3:GetBucketLocation",
    "s3:GetBucketVersioning",
    "s3:GetEncryptionConfiguration",
    "s3:GetObject",
    "s3:GetObjectVersion",
    "s3:ListBucket",
    "s3:ListBucketMultipartUploads",
    "s3:ListBucketVersions",
    "s3:ListMultipartUploadParts",
    "s3:PutObject",
}


def as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def load(name: str) -> dict:
    return json.loads((IAM_DIR / FILES[name]).read_text(encoding="utf-8"))


def all_actions(policy: dict) -> set[str]:
    return {
        action
        for statement in policy["Statement"]
        for action in as_list(statement["Action"])
    }


def _matches(value: str, expected, *, wildcard: bool = False) -> bool:
    expected_values = as_list(expected)
    if wildcard:
        return any(fnmatchcase(value, item) for item in expected_values)
    return value in expected_values


def _conditions_match(conditions: dict, context: dict) -> bool:
    for operator, entries in conditions.items():
        for key, expected in entries.items():
            present = key in context
            actual = context.get(key)
            if operator == "Null":
                if str(not present).lower() != str(expected).lower():
                    return False
            elif operator in {"StringEquals", "ArnEquals", "Bool"}:
                if not present or not _matches(str(actual), expected):
                    return False
            elif operator == "StringEqualsIfExists":
                if present and not _matches(str(actual), expected):
                    return False
            elif operator == "ForAllValues:StringLike":
                if present and not all(
                    _matches(str(item), expected, wildcard=True)
                    for item in as_list(actual)
                ):
                    return False
            else:  # pragma: no cover - obliga a ampliar el evaluador al cambiar IAM
                raise AssertionError(f"Operador IAM no evaluado: {operator}")
    return True


def allows(policy: dict, action: str, resource: str, context: dict) -> bool:
    return any(
        statement["Effect"] == "Allow"
        and any(fnmatchcase(action, item) for item in as_list(statement["Action"]))
        and any(fnmatchcase(resource, item) for item in as_list(statement["Resource"]))
        and _conditions_match(statement.get("Condition", {}), context)
        for statement in policy["Statement"]
    )


def effectively_allows(
    execution: dict,
    boundary: dict,
    action: str,
    resource: str,
    context: dict,
) -> bool:
    return allows(execution, action, resource, context) and allows(
        boundary, action, resource, context
    )


class IamPolicyDocumentsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.policies = {name: load(name) for name in FILES}

    def test_documents_are_valid_managed_policy_sized_json(self) -> None:
        self.assertEqual(set(self.policies), set(FILES))
        for name, policy in self.policies.items():
            self.assertEqual(policy["Version"], "2012-10-17", name)
            self.assertTrue(policy["Statement"], name)
            compact = json.dumps(policy, separators=(",", ":"))
            self.assertLessEqual(len(compact), 6144, name)

    def test_no_document_grants_administrator_or_unknown_region(self) -> None:
        for name, policy in self.policies.items():
            rendered = json.dumps(policy)
            self.assertNotIn("AdministratorAccess", rendered, name)
            self.assertNotIn("us-east-1", rendered, name)
            self.assertNotIn('"Action": "*"', rendered, name)
            self.assertNotIn('"Action": ["*"]', rendered, name)

    def test_s3_lifecycle_actions_use_official_iam_names(self) -> None:
        actions = {
            action
            for policy in self.policies.values()
            for action in all_actions(policy)
        }
        self.assertTrue(
            {
                "s3:GetLifecycleConfiguration",
                "s3:PutLifecycleConfiguration",
            }
            <= all_actions(self.policies["bootstrap"])
        )
        self.assertTrue(
            {
                "s3:GetBucketLifecycleConfiguration",
                "s3:PutBucketLifecycleConfiguration",
            }.isdisjoint(actions)
        )

    def test_deploy_caller_assumes_only_required_bootstrap_roles(self) -> None:
        caller = self.policies["caller"]
        statement, = caller["Statement"]
        self.assertEqual(
            set(as_list(statement["Action"])),
            {"sts:AssumeRole", "sts:TagSession"},
        )
        self.assertEqual(len(statement["Resource"]), 3)
        self.assertFalse(any("lookup-role" in arn for arn in statement["Resource"]))
        self.assertTrue(
            all(arn.endswith(f"-{ACCOUNT}-{REGION}") for arn in statement["Resource"])
        )

    def test_cloudformation_write_scope_is_stack_specific(self) -> None:
        write_prefixes = (
            "cloudformation:Create",
            "cloudformation:Delete",
            "cloudformation:Execute",
            "cloudformation:Rollback",
            "cloudformation:Continue",
            "cloudformation:Update",
        )
        expected = {
            "bootstrap": BOOTSTRAP_STACK_ARN,
            "boundary": STACK_ARN,
        }
        for name, resource in expected.items():
            matches = []
            for statement in self.policies[name]["Statement"]:
                actions = as_list(statement["Action"])
                if any(action.startswith(write_prefixes) for action in actions):
                    matches.append(statement)
            self.assertTrue(matches, name)
            self.assertTrue(
                all(statement["Resource"] == resource for statement in matches),
                name,
            )

        self.assertIn(
            "cloudformation:DeleteStack",
            all_actions(self.policies["boundary"]),
        )

    def test_passrole_is_scoped_by_arn_and_destination_service(self) -> None:
        allowed_services = {
            "cloudformation.amazonaws.com",
            "ec2.amazonaws.com",
            "lambda.amazonaws.com",
            "states.amazonaws.com",
        }
        found = set()
        for name in ("execution", "boundary"):
            for statement in self.policies[name]["Statement"]:
                if "iam:PassRole" not in as_list(statement["Action"]):
                    continue
                self.assertNotIn("*", as_list(statement["Resource"]), name)
                services = as_list(
                    statement["Condition"]["StringEquals"][
                        "iam:PassedToService"
                    ]
                )
                found.update(services)
        self.assertEqual(found, allowed_services)

        for name in ("bootstrap", "caller"):
            self.assertNotIn("iam:PassRole", all_actions(self.policies[name]))

    def test_boundary_does_not_block_execution_or_asset_publishing(self) -> None:
        boundary_actions = all_actions(self.policies["boundary"])
        execution_actions = all_actions(self.policies["execution"])
        self.assertTrue(execution_actions <= boundary_actions)
        self.assertTrue(EXPECTED_PUBLISHING_ACTIONS <= boundary_actions)

    def test_cfn_execution_reads_only_exact_bootstrap_version_parameter(self) -> None:
        execution_ssm_statements = [
            statement
            for statement in self.policies["execution"]["Statement"]
            if any(action.startswith("ssm:") for action in as_list(statement["Action"]))
        ]
        self.assertEqual(len(execution_ssm_statements), 1)
        statement, = execution_ssm_statements
        self.assertEqual(as_list(statement["Action"]), ["ssm:GetParameters"])
        self.assertEqual(statement["Resource"], BOOTSTRAP_VERSION_PARAMETER_ARN)

        boundary_matches = [
            statement
            for statement in self.policies["boundary"]["Statement"]
            if statement["Resource"] == BOOTSTRAP_VERSION_PARAMETER_ARN
        ]
        self.assertEqual(len(boundary_matches), 1)
        self.assertTrue(
            {"ssm:GetParameter", "ssm:GetParameters"}
            <= set(as_list(boundary_matches[0]["Action"]))
        )

    def test_execution_policy_covers_services_in_synthesized_sagas_stack(self) -> None:
        _, stacks = build_app(
            {
                "environment": "prod",
                "deploymentScope": "sagas",
                "environments": {
                    "prod": {"stackPrefix": "EnergySharkProd"},
                },
            }
        )
        template = Template.from_stack(stacks.sagas).to_json()
        resource_types = {
            resource["Type"]
            for resource in template["Resources"].values()
            if resource["Type"] != "AWS::CDK::Metadata"
        }
        namespaces_by_resource_type = {
            "AWS::EC2::SecurityGroup": "ec2",
            "AWS::EC2::SecurityGroupEgress": "ec2",
            "AWS::EC2::SecurityGroupIngress": "ec2",
            "AWS::IAM::InstanceProfile": "iam",
            "AWS::IAM::Policy": "iam",
            "AWS::IAM::Role": "iam",
            "AWS::Lambda::Function": "lambda",
            "AWS::Logs::LogGroup": "logs",
            "AWS::SecretsManager::Secret": "secretsmanager",
            "AWS::StepFunctions::StateMachine": "states",
            "AWS::StepFunctions::StateMachineAlias": "states",
            "AWS::StepFunctions::StateMachineVersion": "states",
        }
        self.assertEqual(
            resource_types,
            set(namespaces_by_resource_type),
            "Un recurso nuevo requiere revisar la politica CloudFormation",
        )
        execution_namespaces = {
            action.split(":", 1)[0]
            for action in all_actions(self.policies["execution"])
        }
        self.assertTrue(
            set(namespaces_by_resource_type.values()) <= execution_namespaces
        )
        self.assertEqual(
            sum(
                resource["Type"] == "AWS::Lambda::Function"
                for resource in template["Resources"].values()
            ),
            13,
        )

        remaining_resources = {
            "SellerStateMachine": "AWS::StepFunctions::StateMachine",
            "SellerStateMachineVersion": (
                "AWS::StepFunctions::StateMachineVersion"
            ),
            "SellerStateMachineAlias": "AWS::StepFunctions::StateMachineAlias",
            "BuyerStateMachine": "AWS::StepFunctions::StateMachine",
            "BuyerStateMachineVersion": "AWS::StepFunctions::StateMachineVersion",
            "BuyerStateMachineAlias": "AWS::StepFunctions::StateMachineAlias",
            "ConnectorSagaRoleDefaultPolicyDF593B69": "AWS::IAM::Policy",
            "ConnectorSagaInstanceProfile": "AWS::IAM::InstanceProfile",
        }
        self.assertEqual(len(remaining_resources), 8)
        for logical_id, resource_type in remaining_resources.items():
            self.assertEqual(
                template["Resources"][logical_id]["Type"],
                resource_type,
            )

        state_machine_policy_prefixes = {
            "SellerStateMachineRoleDefaultPolicy",
            "BuyerStateMachineRoleDefaultPolicy",
            "ConnectorSagaRoleDefaultPolicy",
        }
        self.assertEqual(
            {
                prefix
                for prefix in state_machine_policy_prefixes
                if any(
                    logical_id.startswith(prefix)
                    and resource["Type"] == "AWS::IAM::Policy"
                    for logical_id, resource in template["Resources"].items()
                )
            },
            state_machine_policy_prefixes,
        )
        instance_profile, = (
            resource
            for resource in template["Resources"].values()
            if resource["Type"] == "AWS::IAM::InstanceProfile"
        )
        self.assertNotIn("Tags", instance_profile["Properties"])

        tag_restricted_types = {
            "AWS::EC2::SecurityGroup",
            "AWS::IAM::Role",
            "AWS::Lambda::Function",
            "AWS::Logs::LogGroup",
            "AWS::SecretsManager::Secret",
            "AWS::StepFunctions::StateMachine",
        }
        for logical_id, resource in template["Resources"].items():
            if resource["Type"] not in tag_restricted_types:
                continue
            actual_tags = {
                tag["Key"]: tag["Value"]
                for tag in resource.get("Properties", {}).get("Tags", [])
            }
            self.assertEqual(actual_tags, REQUIRED_TAGS, logical_id)

        secrets = {
            resource["Properties"]["Name"]: resource
            for resource in template["Resources"].values()
            if resource["Type"] == "AWS::SecretsManager::Secret"
        }
        self.assertEqual(
            set(secrets),
            {
                "EnergySharkProd-Sagas-Database",
                "EnergySharkProd-Sagas-Wallet",
            },
        )
        for resource in secrets.values():
            self.assertEqual(resource["DeletionPolicy"], "Retain")
            self.assertEqual(resource["UpdateReplacePolicy"], "Retain")

    def test_state_machine_names_match_effective_iam_scope(self) -> None:
        _, stacks = build_app(
            {
                "environment": "prod",
                "deploymentScope": "sagas",
                "environments": {
                    "prod": {"stackPrefix": "EnergySharkProd"},
                },
            }
        )
        resources = Template.from_stack(stacks.sagas).to_json()["Resources"]
        machines = {
            logical_id: resource
            for logical_id, resource in resources.items()
            if resource["Type"] == "AWS::StepFunctions::StateMachine"
        }
        self.assertEqual(set(machines), set(PRODUCTION_STATE_MACHINE_ARNS))

        execution = self.policies["execution"]
        boundary = self.policies["boundary"]
        request_tags = {
            f"aws:RequestTag/{key}": value
            for key, value in REQUIRED_TAGS.items()
        }
        lifecycle_actions = {
            "states:CreateStateMachineAlias",
            "states:DeleteStateMachine",
            "states:DeleteStateMachineAlias",
            "states:DeleteStateMachineVersion",
            "states:DescribeStateMachine",
            "states:DescribeStateMachineAlias",
            "states:ListStateMachineAliases",
            "states:ListStateMachineVersions",
            "states:ListTagsForResource",
            "states:PublishStateMachineVersion",
            "states:TagResource",
            "states:UntagResource",
            "states:UpdateStateMachine",
            "states:UpdateStateMachineAlias",
        }
        for logical_id, arn in PRODUCTION_STATE_MACHINE_ARNS.items():
            properties = machines[logical_id]["Properties"]
            self.assertEqual(
                properties["StateMachineName"],
                arn.rsplit(":", 1)[-1],
            )
            self.assertTrue(
                effectively_allows(
                    execution,
                    boundary,
                    "states:CreateStateMachine",
                    arn,
                    request_tags,
                )
            )
            for action in lifecycle_actions:
                self.assertTrue(
                    effectively_allows(execution, boundary, action, arn, {}),
                    f"{logical_id}: {action}",
                )
            # AWS agrega el calificador de versión o alias al ARN base.
            for qualifier in ("1", "live"):
                qualified_arn = f"{arn}:{qualifier}"
                self.assertTrue(
                    effectively_allows(
                        execution,
                        boundary,
                        "states:DescribeStateMachine",
                        qualified_arn,
                        {},
                    ),
                    qualified_arn,
                )

        for generated_name in (
            "SellerStateMachine-JGRKAjWiJDSA",
            "BuyerStateMachine-wHBeRoAQfQdg",
        ):
            generated_arn = (
                f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:"
                f"{generated_name}"
            )
            self.assertFalse(
                effectively_allows(
                    execution,
                    boundary,
                    "states:CreateStateMachine",
                    generated_arn,
                    request_tags,
                )
            )

    def test_execution_policy_covers_resource_lifecycle_and_rollback(self) -> None:
        required_by_resource = {
            "AWS::EC2::SecurityGroup": {
                "ec2:CreateSecurityGroup",
                "ec2:CreateTags",
                "ec2:DeleteSecurityGroup",
                "ec2:DeleteTags",
                "ec2:DescribeSecurityGroups",
                "ec2:RevokeSecurityGroupEgress",
            },
            "AWS::EC2::SecurityGroupEgress": {
                "ec2:AuthorizeSecurityGroupEgress",
                "ec2:RevokeSecurityGroupEgress",
            },
            "AWS::EC2::SecurityGroupIngress": {
                "ec2:AuthorizeSecurityGroupIngress",
                "ec2:RevokeSecurityGroupIngress",
            },
            "AWS::IAM::InstanceProfile": {
                "iam:AddRoleToInstanceProfile",
                "iam:CreateInstanceProfile",
                "iam:DeleteInstanceProfile",
                "iam:GetInstanceProfile",
                "iam:RemoveRoleFromInstanceProfile",
            },
            "AWS::IAM::Policy": {
                "iam:DeleteRolePolicy",
                "iam:GetRolePolicy",
                "iam:PutRolePolicy",
            },
            "AWS::IAM::Role": {
                "iam:CreateRole",
                "iam:DeleteRole",
                "iam:GetRole",
                "iam:PassRole",
                "iam:TagRole",
                "iam:UntagRole",
                "iam:UpdateAssumeRolePolicy",
            },
            "AWS::Lambda::Function": {
                "lambda:CreateFunction",
                "lambda:DeleteFunction",
                "lambda:GetFunction",
                "lambda:GetFunctionConfiguration",
                "lambda:ListTags",
                "lambda:TagResource",
                "lambda:UntagResource",
                "lambda:UpdateFunctionCode",
                "lambda:UpdateFunctionConfiguration",
            },
            "AWS::Logs::LogGroup": {
                "logs:CreateLogGroup",
                "logs:DeleteLogGroup",
                "logs:PutRetentionPolicy",
                "logs:TagResource",
                "logs:UntagResource",
            },
            "AWS::SecretsManager::Secret": {
                "secretsmanager:CreateSecret",
                "secretsmanager:DeleteSecret",
                "secretsmanager:DescribeSecret",
                "secretsmanager:GetRandomPassword",
                "secretsmanager:TagResource",
                "secretsmanager:UntagResource",
                "secretsmanager:UpdateSecret",
            },
            "AWS::StepFunctions::StateMachine": {
                "states:CreateStateMachine",
                "states:DeleteStateMachine",
                "states:DescribeStateMachine",
                "states:TagResource",
                "states:UntagResource",
                "states:UpdateStateMachine",
            },
            "AWS::StepFunctions::StateMachineAlias": {
                "states:CreateStateMachineAlias",
                "states:DeleteStateMachineAlias",
                "states:DescribeStateMachineAlias",
                "states:UpdateStateMachineAlias",
            },
            "AWS::StepFunctions::StateMachineVersion": {
                "states:DeleteStateMachineVersion",
                "states:PublishStateMachineVersion",
            },
        }
        _, stacks = build_app(
            {
                "environment": "prod",
                "deploymentScope": "sagas",
                "environments": {"prod": {"stackPrefix": "EnergySharkProd"}},
            }
        )
        template = Template.from_stack(stacks.sagas).to_json()
        present_types = {
            resource["Type"] for resource in template["Resources"].values()
        }
        execution_actions = all_actions(self.policies["execution"])
        for resource_type, required_actions in required_by_resource.items():
            self.assertIn(resource_type, present_types)
            self.assertTrue(
                required_actions <= execution_actions,
                f"{resource_type}: {required_actions - execution_actions}",
            )

    def test_security_group_permissions_are_limited_to_production_vpc(self) -> None:
        execution = self.policies["execution"]["Statement"]
        boundary = self.policies["boundary"]["Statement"]

        execution_create, = (
            statement
            for statement in execution
            if as_list(statement["Action"]) == ["ec2:CreateSecurityGroup"]
        )
        self.assertEqual(
            set(execution_create["Resource"]),
            {PRODUCTION_VPC_ARN, SECURITY_GROUP_ARN},
        )
        self.assertNotIn("Condition", execution_create)

        create_tags, = (
            statement
            for statement in execution
            if as_list(statement["Action"]) == ["ec2:CreateTags"]
        )
        self.assertEqual(create_tags["Resource"], SECURITY_GROUP_ARN)
        self.assertEqual(
            create_tags["Condition"]["ArnEquals"]["ec2:Vpc"],
            PRODUCTION_VPC_ARN,
        )
        for key, value in REQUIRED_TAGS.items():
            self.assertEqual(
                create_tags["Condition"]["StringEqualsIfExists"][
                    f"aws:RequestTag/{key}"
                ],
                value,
            )
        self.assertEqual(
            set(
                create_tags["Condition"]["ForAllValues:StringLike"][
                    "aws:TagKeys"
                ]
            ),
            {"Environment", "ManagedBy", "Project", "aws:*"},
        )

        mutation, = (
            statement
            for statement in execution
            if "ec2:DeleteSecurityGroup" in as_list(statement["Action"])
            and "StringEquals" in statement["Condition"]
        )
        self.assertIn("ec2:RevokeSecurityGroupEgress", as_list(mutation["Action"]))
        self.assertEqual(mutation["Resource"], SECURITY_GROUP_ARN)
        self.assertEqual(
            mutation["Condition"]["ArnEquals"]["ec2:Vpc"],
            PRODUCTION_VPC_ARN,
        )
        self.assertEqual(
            mutation["Condition"]["StringEquals"][
                "aws:ResourceTag/aws:cloudformation:stack-name"
            ],
            "EnergySharkProd-Sagas",
        )

        boundary_create, = (
            statement
            for statement in boundary
            if as_list(statement["Action"]) == ["ec2:CreateSecurityGroup"]
        )
        self.assertEqual(
            set(boundary_create["Resource"]),
            {PRODUCTION_VPC_ARN, SECURITY_GROUP_ARN},
        )
        boundary_mutation, = (
            statement
            for statement in boundary
            if "ec2:DeleteSecurityGroup" in as_list(statement["Action"])
        )
        self.assertEqual(boundary_mutation["Resource"], SECURITY_GROUP_ARN)
        self.assertEqual(
            boundary_mutation["Condition"]["ArnEquals"]["ec2:Vpc"],
            PRODUCTION_VPC_ARN,
        )
        self.assertNotIn("StringEqualsIfExists", boundary_mutation["Condition"])
        self.assertNotIn(
            "ec2:CreateAction",
            json.dumps(boundary_mutation["Condition"]),
        )

    def test_initial_default_egress_and_failed_group_can_be_cleaned_before_tags(
        self,
    ) -> None:
        execution_revoke, = (
            statement
            for statement in self.policies["execution"]["Statement"]
            if "ec2:RevokeSecurityGroupEgress" in as_list(statement["Action"])
            and "Null" in statement.get("Condition", {})
        )
        self.assertIn("ec2:DeleteSecurityGroup", as_list(execution_revoke["Action"]))
        self.assertEqual(execution_revoke["Resource"], SECURITY_GROUP_ARN)
        self.assertEqual(
            execution_revoke["Condition"]["ArnEquals"]["ec2:Vpc"],
            PRODUCTION_VPC_ARN,
        )
        self.assertEqual(
            execution_revoke["Condition"]["Bool"]["aws:ViaAWSService"],
            "true",
        )
        self.assertEqual(
            execution_revoke["Condition"]["Null"][
                "aws:ResourceTag/aws:cloudformation:stack-name"
            ],
            "true",
        )

        boundary_revoke = [
            statement
            for statement in self.policies["boundary"]["Statement"]
            if "ec2:RevokeSecurityGroupEgress" in as_list(statement["Action"])
        ]
        self.assertEqual(len(boundary_revoke), 1)
        statement, = boundary_revoke
        self.assertEqual(statement["Resource"], SECURITY_GROUP_ARN)
        self.assertEqual(
            statement["Condition"]["ArnEquals"]["ec2:Vpc"],
            PRODUCTION_VPC_ARN,
        )
        self.assertFalse(
            any(
                "ResourceTag" in key
                for operator in statement["Condition"].values()
                for key in operator
            )
        )

    def test_security_group_lifecycle_conditions_cover_before_and_after_tagging(
        self,
    ) -> None:
        execution = self.policies["execution"]
        boundary = self.policies["boundary"]
        security_group = SAMPLE_SECURITY_GROUP_ARN
        base = {
            "ec2:Vpc": PRODUCTION_VPC_ARN,
            "aws:ViaAWSService": "true",
        }

        for action in (
            "ec2:DeleteSecurityGroup",
            "ec2:RevokeSecurityGroupEgress",
        ):
            self.assertTrue(
                effectively_allows(
                    execution, boundary, action, security_group, base
                ),
                action,
            )

        self.assertFalse(
            effectively_allows(
                execution,
                boundary,
                "ec2:DeleteSecurityGroup",
                security_group,
                {"ec2:Vpc": PRODUCTION_VPC_ARN},
            )
        )
        self.assertFalse(
            effectively_allows(
                execution,
                boundary,
                "ec2:DeleteSecurityGroup",
                security_group,
                {
                    "ec2:Vpc": (
                        f"arn:aws:ec2:{REGION}:{ACCOUNT}:vpc/vpc-distinta"
                    ),
                    "aws:ViaAWSService": "true",
                },
            )
        )

        saga_tagged = {
            **base,
            "aws:ResourceTag/aws:cloudformation:stack-name": (
                "EnergySharkProd-Sagas"
            ),
        }
        for action in (
            "ec2:AuthorizeSecurityGroupEgress",
            "ec2:AuthorizeSecurityGroupIngress",
            "ec2:DeleteSecurityGroup",
            "ec2:DeleteTags",
            "ec2:RevokeSecurityGroupEgress",
            "ec2:RevokeSecurityGroupIngress",
        ):
            self.assertTrue(
                effectively_allows(
                    execution, boundary, action, security_group, saga_tagged
                ),
                action,
            )

        other_stack = {
            **base,
            "aws:ResourceTag/aws:cloudformation:stack-name": "E2-Production",
        }
        for action in (
            "ec2:AuthorizeSecurityGroupIngress",
            "ec2:DeleteSecurityGroup",
            "ec2:RevokeSecurityGroupEgress",
        ):
            self.assertFalse(
                effectively_allows(
                    execution, boundary, action, security_group, other_stack
                ),
                action,
            )

    def test_standalone_create_tags_allows_split_cloudformation_batches_only(
        self,
    ) -> None:
        execution = self.policies["execution"]
        boundary = self.policies["boundary"]
        security_group = SAMPLE_SECURITY_GROUP_ARN

        batches = (
            {
                "aws:TagKeys": list(REQUIRED_TAGS),
                "ec2:CreateAction": "CreateTags",
                **{
                    f"aws:RequestTag/{key}": value
                    for key, value in REQUIRED_TAGS.items()
                },
            },
            {
                "aws:TagKeys": [
                    "aws:cloudformation:logical-id",
                ],
                "ec2:CreateAction": "CreateTags",
            },
            {
                "aws:TagKeys": ["Project"],
                "aws:RequestTag/Project": "EnergyShark",
            },
        )
        reproduced_context = {"ec2:Vpc": PRODUCTION_VPC_ARN, **batches[0]}
        legacy_boundary = json.loads(json.dumps(boundary))
        legacy_ec2, = (
            statement
            for statement in legacy_boundary["Statement"]
            if "ec2:CreateTags" in as_list(statement["Action"])
        )
        legacy_ec2["Condition"]["StringEqualsIfExists"] = {
            "ec2:CreateAction": "CreateSecurityGroup"
        }
        self.assertTrue(
            allows(
                execution,
                "ec2:CreateTags",
                security_group,
                reproduced_context,
            )
        )
        self.assertFalse(
            allows(
                legacy_boundary,
                "ec2:CreateTags",
                security_group,
                reproduced_context,
            )
        )
        self.assertTrue(
            allows(
                boundary,
                "ec2:CreateTags",
                security_group,
                reproduced_context,
            )
        )
        for batch in batches:
            self.assertTrue(
                effectively_allows(
                    execution,
                    boundary,
                    "ec2:CreateTags",
                    security_group,
                    {"ec2:Vpc": PRODUCTION_VPC_ARN, **batch},
                )
            )

        denied = (
            {
                "ec2:Vpc": PRODUCTION_VPC_ARN,
                "aws:TagKeys": ["Owner"],
                "aws:RequestTag/Owner": "grupo10",
            },
            {
                "ec2:Vpc": PRODUCTION_VPC_ARN,
                "aws:TagKeys": ["Project"],
                "aws:RequestTag/Project": "OtroProyecto",
            },
            {
                "ec2:Vpc": (
                    f"arn:aws:ec2:{REGION}:{ACCOUNT}:vpc/vpc-distinta"
                ),
                "aws:TagKeys": ["Project"],
                "aws:RequestTag/Project": "EnergyShark",
            },
        )
        for context in denied:
            self.assertFalse(
                effectively_allows(
                    execution,
                    boundary,
                    "ec2:CreateTags",
                    security_group,
                    context,
                )
            )

    def test_effective_intersection_covers_pending_resource_lifecycle(self) -> None:
        execution = self.policies["execution"]
        boundary = self.policies["boundary"]
        request_tags = {
            f"aws:RequestTag/{key}": value
            for key, value in REQUIRED_TAGS.items()
        }
        saga_security_group = {
            "ec2:Vpc": PRODUCTION_VPC_ARN,
            "aws:ResourceTag/aws:cloudformation:stack-name": (
                "EnergySharkProd-Sagas"
            ),
        }
        cases = (
            (
                "13 Lambda Functions: create",
                SAMPLE_LAMBDA_ARN,
                ("lambda:CreateFunction",),
                request_tags,
            ),
            (
                "13 Lambda Functions: read/update/delete/tags/concurrency",
                SAMPLE_LAMBDA_ARN,
                (
                    "lambda:DeleteFunction",
                    "lambda:DeleteFunctionConcurrency",
                    "lambda:GetFunction",
                    "lambda:GetFunctionConfiguration",
                    "lambda:GetFunctionConcurrency",
                    "lambda:ListTags",
                    "lambda:PutFunctionConcurrency",
                    "lambda:TagResource",
                    "lambda:UntagResource",
                    "lambda:UpdateFunctionCode",
                    "lambda:UpdateFunctionConfiguration",
                ),
                {},
            ),
            (
                "2 State Machines: create",
                SAMPLE_STATE_MACHINE_ARN,
                ("states:CreateStateMachine",),
                request_tags,
            ),
            (
                "2 State Machines, 2 Versions y 2 Aliases: lifecycle",
                SAMPLE_STATE_MACHINE_ARN,
                (
                    "states:CreateStateMachineAlias",
                    "states:DeleteStateMachine",
                    "states:DeleteStateMachineAlias",
                    "states:DeleteStateMachineVersion",
                    "states:DescribeStateMachine",
                    "states:DescribeStateMachineAlias",
                    "states:ListStateMachineAliases",
                    "states:ListStateMachineVersions",
                    "states:ListTagsForResource",
                    "states:PublishStateMachineVersion",
                    "states:TagResource",
                    "states:UntagResource",
                    "states:UpdateStateMachine",
                    "states:UpdateStateMachineAlias",
                ),
                {},
            ),
            (
                "3 IAM policies",
                SAMPLE_ROLE_ARN,
                (
                    "iam:DeleteRolePolicy",
                    "iam:GetRolePolicy",
                    "iam:PutRolePolicy",
                ),
                {},
            ),
            (
                "1 Instance Profile",
                SAMPLE_PROFILE_ARN,
                (
                    "iam:AddRoleToInstanceProfile",
                    "iam:CreateInstanceProfile",
                    "iam:DeleteInstanceProfile",
                    "iam:GetInstanceProfile",
                    "iam:RemoveRoleFromInstanceProfile",
                ),
                {},
            ),
            (
                "4 security-group rules",
                SAMPLE_SECURITY_GROUP_ARN,
                (
                    "ec2:AuthorizeSecurityGroupEgress",
                    "ec2:AuthorizeSecurityGroupIngress",
                    "ec2:RevokeSecurityGroupEgress",
                    "ec2:RevokeSecurityGroupIngress",
                ),
                saga_security_group,
            ),
        )
        for label, resource, actions, context in cases:
            for action in actions:
                self.assertTrue(
                    allows(execution, action, resource, context),
                    f"CfnExecution bloquea {label}: {action}",
                )
                self.assertTrue(
                    allows(boundary, action, resource, context),
                    f"Boundary bloquea {label}: {action}",
                )
                self.assertTrue(
                    effectively_allows(
                        execution, boundary, action, resource, context
                    ),
                    f"Interseccion bloquea {label}: {action}",
                )

        for service in (
            "lambda.amazonaws.com",
            "states.amazonaws.com",
            "ec2.amazonaws.com",
        ):
            context = {"iam:PassedToService": service}
            self.assertTrue(
                effectively_allows(
                    execution,
                    boundary,
                    "iam:PassRole",
                    SAMPLE_ROLE_ARN,
                    context,
                ),
                service,
            )

    def test_effective_intersection_rejects_unrelated_deployment_contexts(
        self,
    ) -> None:
        execution = self.policies["execution"]
        boundary = self.policies["boundary"]
        denied = (
            (
                "lambda:CreateFunction",
                SAMPLE_LAMBDA_ARN,
                {
                    **{
                        f"aws:RequestTag/{key}": value
                        for key, value in REQUIRED_TAGS.items()
                    },
                    "aws:RequestTag/Project": "OtroProyecto",
                },
            ),
            (
                "lambda:CreateFunction",
                f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:E2-Backend",
                {
                    f"aws:RequestTag/{key}": value
                    for key, value in REQUIRED_TAGS.items()
                },
            ),
            (
                "iam:PassRole",
                SAMPLE_ROLE_ARN,
                {"iam:PassedToService": "ecs.amazonaws.com"},
            ),
            (
                "ec2:AuthorizeSecurityGroupIngress",
                SAMPLE_SECURITY_GROUP_ARN,
                {
                    "ec2:Vpc": f"arn:aws:ec2:{REGION}:{ACCOUNT}:vpc/vpc-ajena",
                    "aws:ResourceTag/aws:cloudformation:stack-name": (
                        "EnergySharkProd-Sagas"
                    ),
                },
            ),
            (
                "ec2:DeleteSecurityGroup",
                SAMPLE_SECURITY_GROUP_ARN,
                {
                    "ec2:Vpc": PRODUCTION_VPC_ARN,
                    "aws:ResourceTag/aws:cloudformation:stack-name": "E2-Production",
                    "aws:ViaAWSService": "true",
                },
            ),
        )
        for action, resource, context in denied:
            self.assertFalse(
                effectively_allows(
                    execution, boundary, action, resource, context
                ),
                action,
            )

    def test_boundary_change_does_not_grant_ec2_to_other_versioned_policies(
        self,
    ) -> None:
        for name in ("bootstrap", "caller"):
            self.assertFalse(
                any(
                    action.startswith("ec2:")
                    for action in all_actions(self.policies[name])
                ),
                name,
            )

    def test_boundary_lists_resources_only_for_sagas_stack(self) -> None:
        matching = [
            statement
            for statement in self.policies["boundary"]["Statement"]
            if "cloudformation:ListStackResources"
            in as_list(statement["Action"])
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0]["Resource"], STACK_ARN)

    def test_boundary_does_not_allow_other_stack_or_bootstrap_mutation(self) -> None:
        rendered = json.dumps(self.policies["boundary"])
        self.assertNotIn("ExistingInfrastructure", rendered)
        self.assertNotIn("Monitoring", rendered)
        self.assertNotIn("stack/*", rendered)
        self.assertNotIn("role/cdk-hnb659fds-*", rendered)

    def test_wildcard_resources_are_documented_exceptions(self) -> None:
        allowed = {
            "cloudformation:DescribeAccountLimits",
            "cloudformation:GetTemplateSummary",
            "cloudformation:ListStacks",
            "cloudformation:ValidateTemplate",
            "ec2:DescribeSecurityGroups",
            "ec2:DescribeSubnets",
            "ec2:DescribeVpcs",
            "ecr:GetAuthorizationToken",
            "logs:DescribeLogGroups",
            "secretsmanager:GetRandomPassword",
            "sts:GetCallerIdentity",
        }
        for name, policy in self.policies.items():
            for statement in policy["Statement"]:
                if statement["Resource"] != "*":
                    continue
                self.assertTrue(set(as_list(statement["Action"])) <= allowed, name)


if __name__ == "__main__":
    unittest.main()
