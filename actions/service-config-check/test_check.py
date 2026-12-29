import tempfile
import unittest
from pathlib import Path

import yaml

import check


VALID = {
    "schema.yaml": {
        "schemaVersion": 1,
        "fields": {"server.port": "integer", "logger.level": "string", "s3.bucket": "string"},
    },
    "defaults.yaml": {
        "uniauth": {"config": {"server": {"port": 8000}, "logger": {"level": "info"}}}
    },
    "uat.yaml": {"uniauth": {"config": {"s3": {"bucket": "uat-bucket"}}}},
    "prod.yaml": {"uniauth": {"config": {"s3": {"bucket": "prod-bucket"}}}},
}


class CheckTest(unittest.TestCase):
    def write(self, root: Path, files: dict) -> None:
        service = root / "服务配置" / "uniauth"
        service.mkdir(parents=True)
        for name, data in files.items():
            (service / name).write_text(yaml.safe_dump(data, sort_keys=False))

    def run_check(self, files: dict) -> int:
        old = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, files)
            import os
            os.chdir(root)
            try:
                return check.main()
            except SystemExit as exc:
                return exc.code
            finally:
                os.chdir(old)

    def test_snake_case_field_name_is_allowed(self):
        files = {
            "schema.yaml": {
                "schemaVersion": 1,
                "fields": {"max_pdf_pages": "integer"},
            },
            "defaults.yaml": {"uniauth": {"config": {"max_pdf_pages": 10}}},
            "uat.yaml": {"uniauth": {"config": {}}},
            "prod.yaml": {"uniauth": {"config": {}}},
        }
        self.assertEqual(self.run_check(files), 0)

    def test_valid_config_passes(self):
        self.assertEqual(self.run_check(VALID), 0)

    def test_unknown_field_rejected(self):
        files = dict(VALID)
        files["prod.yaml"] = {"uniauth": {"config": {"s3": {"bucket": "x"}, "extra": 1}}}
        self.assertNotEqual(self.run_check(files), 0)

    def test_secret_field_rejected(self):
        files = dict(VALID)
        files["schema.yaml"] = {
            "schemaVersion": 1,
            "fields": {"s3.password": {"type": "string", "secret": True}},
        }
        self.assertNotEqual(self.run_check(files), 0)

    def test_unknown_wrapper_key_rejected(self):
        files = dict(VALID)
        files["prod.yaml"] = {"uniauth": {"config": {"s3": {"bucket": "x"}}, "confg": {"a": 1}}}
        self.assertNotEqual(self.run_check(files), 0)

    def test_compound_camel_secret_rejected(self):
        files = dict(VALID)
        files["schema.yaml"] = {
            "schemaVersion": 1,
            "fields": {"s3.secretKey": "string"},
        }
        files["defaults.yaml"] = {"uniauth": {"config": {"s3": {"secretKey": "x"}}}}
        files["uat.yaml"] = {"uniauth": {"config": {"s3": {"secretKey": "x"}}}}
        files["prod.yaml"] = {"uniauth": {"config": {"s3": {"secretKey": "x"}}}}
        self.assertNotEqual(self.run_check(files), 0)

    def test_fused_sensitive_names_rejected(self):
        for field, leaf in (("api.apiKey", "apiKey"), ("jwt.privateKey", "privateKey")):
            files = dict(VALID)
            files["schema.yaml"] = {"schemaVersion": 1, "fields": {field: "string"}}
            files["defaults.yaml"] = {"uniauth": {"config": {field.split(".")[0]: {leaf: "x"}}}}
            files["uat.yaml"] = {"uniauth": {"config": {field.split(".")[0]: {leaf: "x"}}}}
            files["prod.yaml"] = {"uniauth": {"config": {field.split(".")[0]: {leaf: "x"}}}}
            with self.subTest(field=field):
                self.assertNotEqual(self.run_check(files), 0)

    def test_missing_schema_field_rejected(self):
        files = dict(VALID)
        files["prod.yaml"] = {"uniauth": {"config": {"s3": {"bucket": "x"}}}}
        files["schema.yaml"] = {
            "schemaVersion": 1,
            "fields": {"server.port": "integer", "logger.level": "string", "s3.bucket": "string", "new.field": "string"},
        }
        self.assertNotEqual(self.run_check(files), 0)


if __name__ == "__main__":
    unittest.main()
