# Checking an unsigned Windows Store build

This check is for release maintainers. It does not publish an app or replace the release readiness review. The archived 1.0.0-beta distribution keeps its own recorded target, checks and assets. A new rehearsal uses the exact bytes of the editor's `packaging/release.json`. Never edit an archived record to make another build pass.

Run the following command in this repository using Python 3.11 or later. Set `$package` to the MSIX produced by the editor build and `$source` to its release identity file. Keep the generated `msix-report.json` beside the package.

```powershell
py -3 -B scripts/check_store_candidate.py --package $package --editor-identity $source --local-preview
```

A local preview has a separate test identity. For an unsigned candidate built with a reserved identity, replace `--local-preview` with `--store-identity $identity`. The local JSON file must contain exactly the four public values `Name`, `Publisher`, `PublisherDisplayName` and `DisplayName` for that product. Never include private keys, passwords or authentication data. Use a separate identity and run for each market.

The checker compares the source digest with the reported identities of both unpacked programs. It also reads the MSIX without executing its programs, checks the app entry, package identity, architecture, capability and inventory, hashes the payload files, and checks the embedded runtime and worker metadata. The report accompanies the build and is not independent proof of provenance. Replacing or signing the package changes its digest and requires a separate verification record.

A successful check still returns `publicationApproved: false`. Before any public release, separately review the approved source revision, Store reservation, supported systems, signing and certification, installation, update, rollback and recovery behavior, disclosure and distribution rights, current screenshots and support links. Keep private test artifacts out of the public archive.
