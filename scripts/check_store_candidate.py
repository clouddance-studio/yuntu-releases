"""Read-only comparison of a built, unsigned MSIX with the editor's release identity.

This is an artifact check. It neither grants publication approval nor edits historical targets.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote
import xml.etree.ElementTree as ET
from zipfile import ZipFile, BadZipFile

LOCAL = dict(Name="YuntuEditor.LocalPreview", Publisher="CN=Yuntu Local Preview",
             PublisherDisplayName="Yuntu Local Preview", DisplayName="Yuntu Editor (Local Preview)")
MAIN = "yuntu-editor.exe"
WORKER = "modules/export/yuntu-exporter.exe"
MANIFEST = "payload-manifest.json"
APPX = "AppxManifest.xml"
FOUNDATION = "{http://schemas.microsoft.com/appx/manifest/foundation/windows10}"
RESCAP = "{http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities}"
ASSETS = {"Assets/StoreLogo.png", "Assets/Square44x44Logo.png", "Assets/Square150x150Logo.png"}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        need(key not in obj, "Duplicate JSON key")
        obj[key] = value
    return obj


def parse(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique)


def fingerprint(data):
    return dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def compare_build(release_bytes, editor, worker):
    source = parse(release_bytes)
    need(source["format"] == "yuntu-editor-release-identity/1" and source["product"] == "Yuntu Editor"
         and source["channel"] in ("alpha", "beta", "stable")
         and re.fullmatch(r"[1-9][0-9]{0,4}\.(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})\.0",
                          source["windowsFileVersion"])
         and max(map(int, source["windowsFileVersion"].split("."))) <= 65535, "Invalid source identity")
    for program in (editor, worker):
        need(program["format"] == "yuntu-editor-build-identity/1" and program["profile"] == "release"
             and program["target"] == "x86_64-pc-windows-gnullvm"
             and program["identitySha256"] == fingerprint(release_bytes)["sha256"]
             and all(program[k] == source[k] for k in ("product", "version", "windowsFileVersion", "channel")),
             "Executable and editor identity differ")
    need(worker["protocol"] == "yuntu-export-worker/1", "Unexpected worker protocol")
    return source


def compare_manifest(raw, identity, version):
    xml = ET.fromstring(raw)
    ns = FOUNDATION
    need(xml.tag == ns + "Package" and len(xml.findall(ns + "Identity")) == 1, "Invalid package manifest")
    need(xml.find(ns + "Identity").attrib == dict(Name=identity["Name"], Publisher=identity["Publisher"],
         Version=version, ProcessorArchitecture="x64"), "MSIX identity differs")
    for key in ("DisplayName", "PublisherDisplayName"):
        need(xml.findtext(ns + "Properties/" + ns + key) == identity[key], "MSIX display names differ")
    apps = xml.findall(ns + "Applications/" + ns + "Application")
    need(len(apps) == 1 and apps[0].attrib == dict(Id="YuntuEditor", Executable=MAIN,
         EntryPoint="Windows.FullTrustApplication"), "Unexpected app entry")
    caps = list(xml.find(ns + "Capabilities"))
    need(len(caps) == 1 and caps[0].tag == RESCAP + "Capability" and caps[0].attrib == {"Name": "runFullTrust"},
         "Unexpected package capabilities")


def verify(package, editor_identity, store_identity=None):
    report = parse((package.parent / "msix-report.json").read_bytes())
    kind = "store-candidate" if store_identity else "local-preview"
    identity = parse(store_identity.read_bytes()) if store_identity else LOCAL
    if store_identity:
        need(set(identity) == set(LOCAL) and all(isinstance(identity[k], str) and identity[k].strip()
             and identity[k].casefold() != v.casefold() for k, v in LOCAL.items()), "Preview values in Store identity")
    need(report["format"] == "yuntu-msix-verification/1" and report["kind"] == kind and report["signed"] is False
         and report["identity"] == identity, "Package mode or identity mismatch")
    source = compare_build(editor_identity.read_bytes(), report["editor"], report["worker"])
    with package.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    need(package.suffix.lower() == ".msix" and report["package"] == dict(
        file=package.name, sha256=actual, bytes=package.stat().st_size), "MSIX digest or name differs")
    with ZipFile(package) as archive:
        members = {}
        seen = set()
        for item in archive.infolist():
            name = unquote(item.filename).replace("\\", "/")
            need(name.casefold() not in seen and 0 <= item.file_size <= 512 * 1024**2
                 and not any(part in ("", ".", "..") for part in name.split("/")), "Invalid archive member")
            members[name] = item
            seen.add(name.casefold())
        need(len(members) <= 10010 and sum(x.file_size for x in members.values()) <= 2 * 1024**3
             and members[APPX].file_size <= 65536 and members[MANIFEST].file_size <= 8 * 1024**2,
             "Archive exceeds supported limits")
        xml, payload = (archive.read(members[name]) for name in (APPX, MANIFEST))
        need(fingerprint(xml) == report["manifest"] and fingerprint(payload) == report["payload"],
             "Manifest digest mismatch")
        compare_manifest(xml, identity, source["windowsFileVersion"])
        data = parse(payload)
        need(data["format"] == "yuntu-editor-windows-payload/1" and data["installScope"] == "store-msix"
             and data["version"] == source["version"] and data["release"] == report["editor"],
             "Wrong payload scope or version")
        files = {row["path"]: dict(bytes=row["bytes"], sha256=row["sha256"]) for row in data["files"]}
        extras = ASSETS | {MANIFEST, APPX, "AppxBlockMap.xml", "[Content_Types].xml"}
        need(len(files) == len(data["files"]) == report["payloadFileCount"] - 1 and not files.keys() & extras
             and set(members) == set(files) | extras and not any(n.lower().startswith("modules/install/") for n in files),
             "Unexpected or missing MSIX content")
        need(report["binaries"] == {p: files[p] for p in (MAIN, WORKER)}, "Executable digests differ")
        for name, claim in files.items():
            with archive.open(members[name]) as stream:
                result = hashlib.file_digest(stream, "sha256").hexdigest()
            need(claim == dict(bytes=members[name].file_size, sha256=result), "Changed payload file: " + name)
        runtime = parse(archive.read(members["resources/yuntu-runtime.json"]))
        module = parse(archive.read(members["modules/export/module.json"]))
        need(runtime["release"] == report["editor"] and module == dict(protocol=report["worker"]["protocol"],
             release=source["version"], **files[WORKER]), "Runtime release or export module differs")
    return dict(mode=kind, version=source["version"], windowsFileVersion=source["windowsFileVersion"],
                sha256=actual, payloadFiles=len(files) + 1, publicationApproved=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--editor-identity", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--local-preview", action="store_true")
    mode.add_argument("--store-identity", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.package, args.editor_identity, args.store_identity), indent=2))
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError, BadZipFile, ET.ParseError) as exc:
        print(f"Rejected: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
