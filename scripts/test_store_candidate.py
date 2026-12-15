"""Synthetic identity and package checks. No publisher data or actual binaries."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import check_store_candidate as gate


def raw(value):
    return json.dumps(value, sort_keys=True).encode()


class StoreTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source.json"
        self.release = dict(format="yuntu-editor-release-identity/1", product="Yuntu Editor",
                            channel="beta", version="2.4.1-beta", windowsFileVersion="2.4.1.0")
        self.source.write_bytes(raw(self.release))
        self.build = dict(self.release, format="yuntu-editor-build-identity/1", profile="release",
                          target="x86_64-pc-windows-gnullvm", identitySha256=gate.fingerprint(raw(self.release))["sha256"])
        self.worker = dict(self.build, protocol="yuntu-export-worker/1")
        self.package = self.root / "preview.msix"
        self.identity = gate.LOCAL
        self.xml = f'''<Package xmlns="{gate.FOUNDATION[1:-1]}" xmlns:r="{gate.RESCAP[1:-1]}">
        <Identity Name="{gate.LOCAL['Name']}" Publisher="{gate.LOCAL['Publisher']}" Version="2.4.1.0" ProcessorArchitecture="x64"/>
        <Properties><DisplayName>{gate.LOCAL['DisplayName']}</DisplayName>
        <PublisherDisplayName>{gate.LOCAL['PublisherDisplayName']}</PublisherDisplayName></Properties>
        <Applications><Application Id="YuntuEditor" Executable="yuntu-editor.exe" EntryPoint="Windows.FullTrustApplication"/></Applications>
        <Capabilities><r:Capability Name="runFullTrust"/></Capabilities></Package>'''.encode()

    def write_fixture(self, changed=None):
        fp = gate.fingerprint
        payload = {gate.MAIN: b"main", gate.WORKER: b"worker",
                   "resources/yuntu-runtime.json": raw(dict(release=self.build)),
                   "modules/export/module.json": raw(dict(protocol=self.worker["protocol"],
                       release=self.build["version"], **fp(b"worker")))}
        manifest = raw(dict(format="yuntu-editor-windows-payload/1", installScope="store-msix",
                            release=self.build, version=self.build["version"],
                            files=[dict(path=k, **fp(v)) for k, v in payload.items()]))
        with ZipFile(self.package, "w") as archive:
            contents = {**payload, gate.MANIFEST: manifest, gate.APPX: self.xml, "AppxBlockMap.xml": b"x",
                        "[Content_Types].xml": b"x", **{k: b"png" for k in gate.ASSETS}}
            for name, data in {**contents, **(changed or {})}.items():
                archive.writestr(name, data)
        report = dict(format="yuntu-msix-verification/1", kind="local-preview", identity=self.identity,
                      editor=self.build, worker=self.worker, signed=False, manifest=fp(self.xml), payload=fp(manifest),
                      package=dict(file=self.package.name, **fp(self.package.read_bytes())), payloadFileCount=len(payload)+1,
                      binaries={k: fp(payload[k]) for k in (gate.MAIN, gate.WORKER)})
        (self.root / "msix-report.json").write_bytes(raw(report))

    def test_version_comes_from_editor(self):
        self.write_fixture()
        result = gate.verify(self.package, self.source)
        self.assertEqual(result["version"], "2.4.1-beta")
        self.assertFalse(result["publicationApproved"])

    def test_wrong_worker_version_or_source_bytes(self):
        self.write_fixture()
        self.source.write_bytes(self.source.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            gate.verify(self.package, self.source)
        worker = copy.copy(self.worker)
        worker["version"] = "2.4.2-beta"
        with self.assertRaises(ValueError):
            gate.compare_build(raw(self.release), self.build, worker)

    def test_reject_preview_in_store_mode(self):
        self.write_fixture()
        store = self.root / "store.json"
        store.write_bytes(raw(gate.LOCAL))
        with self.assertRaises(ValueError):
            gate.verify(self.package, self.source, store)

    def test_wrong_arch_version_or_capability(self):
        for old, new in [(b"x64", b"x86"), (b"2.4.1.0", b"2.4.1.1"), (b"runFullTrust", b"other")]:
            with self.assertRaises(ValueError):
                gate.compare_manifest(self.xml.replace(old, new), self.identity, "2.4.1.0")

    def test_extra_payload_alias_and_wrong_program_even_with_new_outer_digest(self):
        for name in ("modules/install/setup.exe", "Yuntu-Editor.exe", gate.WORKER):
            self.write_fixture({name: b"modified"})
            with self.assertRaises(ValueError):
                gate.verify(self.package, self.source)
