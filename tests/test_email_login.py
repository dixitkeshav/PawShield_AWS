import json
import unittest
from unittest.mock import Mock

from services.api.aws_workflow import email_login

try:
    import botocore  # noqa: F401
except ImportError:
    botocore = None


@unittest.skipUnless(botocore, "AWS SDK is required")
class EmailLoginTest(unittest.TestCase):
    def test_requires_verified_email_and_preserves_cognito_challenges(self):
        body = json.dumps({"email":"volunteer@example.com","password":"Example!7"})
        user = {"Username":"fixture","Enabled":True,"UserStatus":"CONFIRMED",
                "Attributes":[{"Name":"email_verified","Value":"false"}]}
        identity = Mock()
        identity.get_paginator.return_value.paginate.return_value = [{"Users":[user]}]
        self.assertEqual(email_login(body, identity, "client", "pool")[0],401)
        identity.admin_initiate_auth.assert_not_called()

        user["Attributes"][0]["Value"] = "true"
        identity.admin_initiate_auth.return_value = {"ChallengeName":"SOFTWARE_TOKEN_MFA"}
        self.assertEqual(email_login(body, identity, "client", "pool")[0],409)

        identity.admin_initiate_auth.return_value = {"AuthenticationResult":{"IdToken":"fixture-token"}}
        self.assertEqual(email_login(body, identity, "client", "pool"),
                         (200, {"id_token":"fixture-token"}))
        identity.admin_initiate_auth.assert_called_with(
            UserPoolId="pool", ClientId="client", AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME":"fixture","PASSWORD":"Example!7"},
        )
