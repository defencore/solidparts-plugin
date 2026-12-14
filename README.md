# SolidParts for SolidCraft

Browse [SolidParts](https://solidparts.defencore.com/) in SolidCraft and insert a component into the active design. The plugin includes native parts, assemblies, mounting tools and the catalog's original product renders. The entire library works offline after installation.

## Install

Use SolidCraft desktop 0.63.0 or later. In **Settings → Plugins → Install Plugin from URL**, paste the repository address.

```text
https://github.com/defencore/solidparts-plugin
```

Choose **Review package**, check that the publisher repository and plugin name match, then choose **Install**. SolidCraft calls the settings window **Preferences** on some platforms.

If your edition does not offer URL installation, download **solidparts.zip** from the [latest release](https://github.com/defencore/solidparts-plugin/releases/latest) and select **Install plugin**. The automatically generated GitHub source archives cannot be installed.

## Insert a part

1. Open a design and choose **Model → Plugins → SolidParts**.
2. Choose a category, or leave **All categories** selected. Open **Component** to browse the pictures. Search by name or standard, for example `washer` or `ISO 4762`.
3. Choose a **Size**. Turn on **Show specifications** to check dimensions and mounting information. If a previously chosen size is unavailable for the new component, select a size from its list.
4. Where available, choose the component, the component with its mounting tool, or just the tool. Inserting a tool leaves the cutting operation up to you.
5. To place the component away from the active component's origin, turn on **Set placement**. Enter offsets and an optional rotation about X, Y or Z. Turn off **Fit view after insert** to keep the current camera.
6. Choose **Insert component**. One Undo removes the entire insertion.

Each insertion embeds the selected geometry, retaining the source assembly hierarchy. A saved design reopens without the plugin. Installing a catalog update leaves previously inserted components alone. To customize the original model's feature history, download its editable `.sc` from [SolidParts](https://solidparts.defencore.com/). Check nominal dimensions and tolerances before manufacture.

### Permissions and previews

SolidCraft groups its native `component.insert_design` command under **File**. The plugin passes the bundled document directly in memory. It requests no folder access and makes no network requests. Its only other command is `view.fit`. SolidCraft disables file-group commands during viewport previews, so the picker shows catalog pictures and creates geometry only when you choose **Insert component**.

## Catalog updates

GitHub Actions checks the [published catalog](https://solidparts.defencore.com/data/catalog.json) every six hours. Changes to that index or to the plugin source trigger a tested, versioned release. Each package contains a complete snapshot. The plugin never contacts a server from inside a design.

Keep SolidCraft's update checks enabled. When a new version appears in **Settings → Plugins**, choose **Update** and review the package. SolidCraft checks GitHub at startup and daily when enabled. An update requires confirmation. The [website](https://solidparts.defencore.com/) can have newer items between releases.

## Develop and test

The build uses Python 3.12, Pillow, zstandard, Rust 1.93.1 with the WebAssembly target and SolidCraft CLI 0.63.0. It locates `solidcraft-cli` on PATH or inside the macOS app. Set `SOLIDCRAFT_CLI` to override it. The Python package `solidcraft==0.63.0` supplies the headless CLI for CI.

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install Pillow zstandard
rustup target add wasm32-unknown-unknown
python3 -m unittest discover -s tools -p 'test_*.py'
python3 tools/build.py --version 1.0.0
cargo test --locked -p solidparts
```

The build downloads the catalog, checks its model archives, generates the dialog and size index, compiles the Wasm component and runs SolidCraft's checker and host tests. It verifies the final **dist/solidparts.zip** in a temporary plugins folder, including insertion, dimensions, undo, redo and standalone reopening. The Rust tests read the generated catalog, so run them after building.

For local development alongside [the catalog repository](https://github.com/defencore/solidparts), use its already built site or reuse the previous download.

```sh
python3 tools/build.py --site ../solidparts/dist
python3 tools/build.py --reuse
```

To check installation from the published GitHub URL in a temporary profile, run `python3 tools/smoke.py --url`. This keeps your regular plugin settings intact.

### Releases

The [workflow](.github/workflows/release.yml) runs tests on pull requests. On main, a successful build publishes a stable release with one asset named `solidparts.zip`. The release job checks GitHub's SHA-256 against the tested bytes before promoting the draft. Use **Run workflow** with **force** to refresh models or pictures that changed without a catalog index change.

The build validates the host's archive, image, component and dialog limits. A failed build leaves the previous release available. Models are grouped in independently compressed Zstandard frames so the plugin decodes only the selected block. The source repository contains the builder and plugin code. The generated catalog and models are distributed in release packages.

### Sources

- Models and images come from [SolidParts](https://github.com/defencore/solidparts).
- [The WIT contract](wit/plugin.wit) is copied from [SolidCraft 0.63.0](https://github.com/tangency-labs/solidcraft/blob/v0.63.0/crates/craft-plugin/wit/plugin.wit) under the [Apache License 2.0](wit/LICENSE-APACHE).
- See the [SolidCraft plugin guide](https://docs.solidcraft.io/dev/plugins.html) for host capabilities and limitations.
