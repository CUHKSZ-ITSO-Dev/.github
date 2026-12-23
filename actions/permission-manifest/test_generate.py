import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate as manifest


class PermissionManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, files):
        for path, content in files.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

    def patterns(self, repo, service):
        return {
            (entry["match"]["kind"], entry["match"]["pattern"]): entry["evidence"]
            for entry in manifest.build_manifest(self.root, repo, service)["entries"]
        }

    def test_chat_extracts_feature_constants_and_model_template(self):
        self.write({
            "internal/consts/feature.go": (
                "package consts\n"
                "type FeatureID = string\n"
                "const (\n"
                "\tFeatureAIPPT FeatureID = \"feature/chat/aippt\"\n"
                "\tFeatureOpen FeatureID = \"open\"\n"
                ")\n"
            ),
            "internal/controller/chat/config.go": (
                "package chat\n"
                "func config() {\n"
                "\tpoolFeatureIDs := []string{\n"
                "\t\tconsts.FeatureAIPPT, consts.FeatureOpen, \"platform\",\n"
                "\t}\n"
                "\tprecheckFeature(ctx, \"feature/chat/draw\", pool)\n"
                "\t_ = poolFeatureIDs\n"
                "}\n"
            ),
            "internal/service/uniauth/precheck.go": (
                "package uniauth\n"
                "func oneStop() {\n"
                "\tPost(ctx, \"/auth/chat/oneStop\", map[string]any{})\n"
                "\t// /auth/chat/oneStop 注释里的路径不产生证据\n"
                "}\n"
            ),
            "internal/controller/draw/generate.go": (
                "package draw\n"
                "func generate() {\n"
                "\tPrecheckModel(ctx, upn, \"model/image/\", modelID, \"access\", pool)\n"
                "}\n"
            ),
            "internal/testutil/fake.go": (
                "package testutil\n"
                "func fake() { Post(ctx, \"/auth/chat/oneStop\", nil) }\n"
            ),
        })

        got = self.patterns("Chat", "chat")

        self.assertIn(("exact", "feature/chat/aippt#access"), got)
        self.assertEqual(got[("exact", "feature/chat/aippt#access")]["path"], "internal/consts/feature.go")
        self.assertIn(("exact", "open#access"), got)
        self.assertIn(("exact", "platform#access"), got)
        self.assertIn(("exact", "feature/chat/draw#access"), got)
        self.assertIn(("template", "model/image/{modelID}#access"), got)
        self.assertIn(("template", "model/chat/{product}#access"), got)
        self.assertEqual(got[("template", "model/chat/{product}#access")]["path"], "internal/service/uniauth/precheck.go")
        self.assertNotIn(("exact", "feature/chat/project#access"), got)

    def test_doubao_resolves_obj_and_act_constants_without_import_noise(self):
        self.write({
            "internal/controller/task.go": (
                "package controller\n"
                "const (\n"
                "\tnotesAuthObj = \"doubao-speech-service/transcription/notes\"\n"
                "\tnotesAuthAct = \"submit\"\n"
                ")\n"
                "func submit() {\n"
                "\tuniauth.PreCheck(ctx, userID, quotaPool, notesAuthObj, notesAuthAct)\n"
                "}\n"
            ),
            "internal/service/billing/billing.go": (
                "package billing\n"
                "const ServiceName = \"speech\"\n"
                "import \"doubao-speech-service/internal/dao\"\n"
            ),
        })

        got = self.patterns("Doubao-Speech-Service", "doubao-speech-service")

        self.assertEqual(set(got), {("exact", "doubao-speech-service/transcription/notes#submit")})
        self.assertEqual(got[("exact", "doubao-speech-service/transcription/notes#submit")]["path"], "internal/controller/task.go")

    def test_ui_feature_ids_cover_bare_and_namespaced_keys(self):
        self.write({
            "src/contexts/Permission.types.ts": (
                "export const FEATURE_IDS = [\n"
                "  \"feature/chat/aippt\",\n"
                "  \"open\",\n"
                "  \"doubao-speech-service\",\n"
                "] as const;\n"
            ),
            "src/lib/otel/config.ts": 'export const REPLAY_CAPTURE_FEATURE_KEY = "telemetry/session-replay";\n',
        })

        got = self.patterns("UI", "ui")

        self.assertEqual(set(got), {
            ("exact", "feature/chat/aippt#access"),
            ("exact", "open#access"),
            ("exact", "doubao-speech-service#access"),
            ("exact", "telemetry/session-replay#access"),
        })

    def test_gateway_ignores_metrics_labels_and_dynamic_service(self):
        self.write({
            "internal/observability/metrics.go": (
                "package observability\n"
                "const (\n"
                "\tServiceGateway = \"gateway\"\n"
                "\tServiceUnknown = \"unknown\"\n"
                ")\n"
            ),
            "internal/proxy/proxy.go": (
                "package proxy\n"
                "func proxy(service string) {\n"
                "\tuniGf.CheckPermission(ctx, userID, service, \"access\")\n"
                "}\n"
            ),
            "internal/service/auth/callback.go": (
                "package auth\n"
                "func callback() {\n"
                "\tuniGf.CheckPermission(ctx, userID, \"platform\", \"access\")\n"
                "}\n"
            ),
        })

        got = self.patterns("Gateway", "gateway")

        self.assertEqual(set(got), {("exact", "platform#access")})

    def test_open_platform_one_stop_declares_contract_consumers(self):
        self.write({
            "internal/service/client/open_api.go": (
                "package client\n"
                "func local() {}\n"
            ),
            "internal/middlewares/authorize.go": (
                "package middlewares\n"
                "func authorize() {\n"
                "\tclient.OpenPreCheckOneStop(ctx, apiKey, model, \"access\")\n"
                "}\n"
            ),
        })

        got = self.patterns("open-platform", "open-platform")

        self.assertEqual(set(got), {
            ("exact", "open#access"),
            ("template", "model/chat/{product}#access"),
        })

    def test_uniauth_enforce_constants_and_catalog_keys(self):
        self.write({
            "uniauth-gf/internal/service/openPlatform/open.go": (
                "package openPlatform\n"
                "const (\n"
                "\tOpenPlatformFeatureObject = \"open\"\n"
                "\tOpenPlatformAccessAction  = \"access\"\n"
                ")\n"
                "func check(pool string) {\n"
                "\tGetEnforcer().Enforce(pool, OpenPlatformFeatureObject, OpenPlatformAccessAction)\n"
                "}\n"
            ),
            "uniauth-gf/internal/console/permkey/catalog.go": (
                "package permkey\n"
                "const (\n"
                "\tFeedbackView Key = \"feedback#view\"\n"
                "\tFeedbackExport Key = \"feedback#export\"\n"
                ")\n"
            ),
            "uniauth-gf/api/auth/auth.go": (
                "package auth\n"
                "type IAuthV1 interface {\n"
                "\tOpenPreCheckOneStop(ctx context.Context) error\n"
                "}\n"
            ),
        })

        got = self.patterns("UniAuth", "uniauth-gf")

        self.assertEqual(set(got), {
            ("exact", "open#access"),
            ("exact", "feedback#view"),
            ("exact", "feedback#export"),
            ("prefix", "/"),
        })
        self.assertEqual(got[("exact", "open#access")]["path"], "uniauth-gf/internal/service/openPlatform/open.go")

    def test_output_is_sorted_and_has_stable_schema(self):
        self.write({
            "feature.go": (
                "package x\n"
                "func a() { FeatureAllowed(ctx, upn, \"feature/b\") }\n"
                "func b() { FeatureAllowed(ctx, upn, \"feature/a\") }\n"
            ),
        })

        out = manifest.build_manifest(self.root, "R", "s")

        self.assertEqual(out["schemaVersion"], 1)
        self.assertEqual(out["generatedBy"], "permission-manifest@1")
        self.assertEqual([e["match"]["pattern"] for e in out["entries"]], [
            "feature/a#access",
            "feature/b#access",
        ])

    def test_cli_check_reports_missing_and_stale_files(self):
        self.write({
            "feature.go": (
                "package x\n"
                "func a() { FeatureAllowed(ctx, upn, \"feature/a\") }\n"
            ),
        })
        output = self.root / "permission-consumers.json"
        script = Path(__file__).resolve().parent / "generate.py"
        args = ["--root", str(self.root), "--repo", "R", "--service", "s", "--output", str(output)]

        missing = subprocess.run([sys.executable, str(script), *args, "--check"], capture_output=True, text=True)
        self.assertNotEqual(missing.returncode, 0)

        subprocess.run([sys.executable, str(script), *args], check=True, capture_output=True, text=True)
        clean = subprocess.run([sys.executable, str(script), *args, "--check"], capture_output=True, text=True)
        self.assertEqual(clean.returncode, 0, clean.stderr)

        output.write_text("{\"stale\": true}\n", encoding="utf-8")
        stale = subprocess.run([sys.executable, str(script), *args, "--check"], capture_output=True, text=True)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("不一致", stale.stderr)

    def test_services_file_supplies_config_driven_services(self):
        self.write({
            "internal/proxy/proxy.go": (
                "package proxy\n"
                "func proxy(service string) { CheckPermission(ctx, userID, service, \"access\") }\n"
            ),
            "permission-consumers.services": "# 由网关 proxy_host_map 配置维护\nplatform\nlogs/rum\n",
        })

        out = manifest.build_manifest(self.root, "Gateway", "gateway", "permission-consumers.services")
        got = {
            (entry["match"]["kind"], entry["match"]["pattern"]): entry["evidence"]
            for entry in out["entries"]
        }

        self.assertEqual(set(got), {
            ("exact", "platform#access"),
            ("exact", "logs/rum#access"),
        })
        self.assertEqual(got[("exact", "platform#access")]["path"], "permission-consumers.services")
        self.assertEqual(got[("exact", "platform#access")]["ref"], "config service")

    def test_aggregate_builds_sorted_snapshot_and_detects_drift(self):
        import aggregate

        self.write({
            "b/manifest.json": json.dumps({
                "schemaVersion": 1, "repo": "UI", "service": "ui",
                "entries": [{
                    "match": {"kind": "exact", "pattern": "open#access"},
                    "evidence": {"path": "src/a.ts", "ref": "FEATURE_IDS"},
                }],
            }),
            "a/manifest.json": json.dumps({
                "schemaVersion": 1, "repo": "Chat", "service": "chat",
                "entries": [{
                    "match": {"kind": "template", "pattern": "model/chat/{product}#access"},
                    "evidence": {"path": "internal/service/uniauth/precheck.go", "ref": "chatOneStop"},
                }],
            }),
        })
        output = self.root / "consumers.json"
        snapshot = aggregate.build_snapshot([self.root / "b/manifest.json", self.root / "a/manifest.json"])

        self.assertEqual(snapshot["version"], 1)
        self.assertEqual([c["repo"] for c in snapshot["consumers"]], ["Chat", "UI"])
        self.assertEqual(snapshot["consumers"][0]["match"], {
            "kind": "template", "pattern": "model/chat/{product}#access",
        })
        output.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        script = Path(__file__).resolve().parent / "aggregate.py"
        args = [
            "--manifest", str(self.root / "a/manifest.json"),
            "--manifest", str(self.root / "b/manifest.json"),
            "--output", str(output),
        ]
        clean = subprocess.run([sys.executable, str(script), *args, "--check"], capture_output=True, text=True)
        self.assertEqual(clean.returncode, 0, clean.stderr)
        output.write_text("{}\n", encoding="utf-8")
        stale = subprocess.run([sys.executable, str(script), *args, "--check"], capture_output=True, text=True)
        self.assertNotEqual(stale.returncode, 0)

    def test_aggregate_rejects_duplicate_entries(self):
        import aggregate

        self.write({
            "manifest.json": json.dumps({
                "schemaVersion": 1, "repo": "Chat", "service": "chat",
                "entries": [
                    {"match": {"kind": "exact", "pattern": "open#access"}, "evidence": {"path": "a"}},
                    {"match": {"kind": "exact", "pattern": "open#access"}, "evidence": {"path": "b"}},
                ],
            }),
        })
        with self.assertRaises(SystemExit):
            aggregate.build_snapshot([self.root / "manifest.json"])

    def test_repository_mapping_auto_selects_service_and_skips_unmapped(self):
        self.write({
            "internal/feature.go": (
                "package x\n"
                "func a() { FeatureAllowed(ctx, upn, \"feature/chat/aippt\") }\n"
            ),
        })
        script = Path(__file__).resolve().parent / "generate.py"
        mapped = subprocess.run(
            [sys.executable, str(script), "--root", str(self.root), "--repository", "CUHKSZ-ITSO-Dev/Chat", "--check"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(mapped.returncode, 0)  # 还没有生成清单
        subprocess.run(
            [sys.executable, str(script), "--root", str(self.root), "--repository", "CUHKSZ-ITSO-Dev/Chat"],
            check=True, capture_output=True, text=True,
        )
        out = self.root / "permission-consumers.json"
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["repo"], "Chat")
        self.assertEqual(data["service"], "chat")
        self.assertEqual([e["match"]["pattern"] for e in data["entries"]], ["feature/chat/aippt#access"])
        skipped = subprocess.run(
            [sys.executable, str(script), "--root", str(self.root), "--repository", "CUHKSZ-ITSO-Dev/Other"],
            capture_output=True, text=True,
        )
        self.assertEqual(skipped.returncode, 0, skipped.stderr)
        self.assertIn("跳过", skipped.stdout)


if __name__ == "__main__":
    unittest.main()
