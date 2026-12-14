# SolidParts for SolidCraft

Browse [SolidParts](https://solidparts.io/) in SolidCraft and insert a component into the active design. The plugin includes native parts, assemblies, mounting tools and the catalog's original product renders. The entire library works offline after installation.

## Install

Use SolidCraft desktop 0.63.0 or later. In **Settings → Plugins → Install Plugin from URL**, paste the repository address.

```text
https://github.com/defencore/solidparts-plugin
```

Choose **Review package**, check that the publisher repository and plugin name match, then choose **Install**. SolidCraft calls the settings window **Preferences** on some platforms.

If your edition does not offer URL installation, download **solidparts.zip** from the [latest release](https://github.com/defencore/solidparts-plugin/releases/latest) and select **Install plugin**. The automatically generated GitHub source archives cannot be installed.

## Insert and edit a part

1. Open a design and choose **Model → Plugins → SolidParts**. The catalog docks on the side. Search by name, standard or size. For example, `ISO 4762 M6x30` selects a screw and preselects its length.
2. Click a matching row to open the insert form. For the picture grid, choose **Pictures** or go directly to **Model → Plugins → Insert part**, then open **Component**. The side panel uses click-to-select. SolidCraft 0.63.0 only supports dragging parts from its built-in library.
3. Check **Size** and **Show specifications**. Where available, choose the component, the component with its mounting tool, or the tool alone. You can use the tool for a later cut.
4. Leave **Geometry** on **Editable when available**. The hint tells you what the selected model supports. **Fixed geometry** embeds a snapshot without editable dimensions.
5. For placement away from the active component's origin, enable **Set placement**. Enter offsets and an optional rotation about X, Y or Z. Turn off **Fit view after insert** to keep the camera.
6. Choose **Insert component**. One Undo removes the entire insertion.

Open **Parameters** in SolidCraft to change a dimension. Each insertion has a separate prefix. For example, in the first M6 flat washer, set `SP1_Height` to `2 mm` to increase its thickness from 1.6 mm. Search for `Height` if your prefix differs. You can also edit sketches and features in the timeline. Saving and reopening works without SolidParts.

**Upgrading from 1.0.0** leaves existing objects unchanged. Reinsert a part with editable geometry to recover its parameters. Check placement and references before removing the old copy.

The plugin imports the selected size, formulas, parameter favorites and supported configuration rules. When rules need a configuration table and none exists, SolidCraft creates an empty Default row. Each assembly keeps its component hierarchy and placements. To use the original size table, joints or motion studies, open the original `.sc` from [SolidParts](https://solidparts.io/). Check fit and placement again after changing assembly dimensions.

## MCP and scripting

After installation and approval in the same SolidCraft profile as the MCP server, use `tools/list` to discover the plugin tools. A typical session uses these calls in order.

| Tool | Example arguments | Result |
| --- | --- | --- |
| `solidparts.search` | `{"query":"flat washer"}` | Matching families with IDs and size counts |
| `solidparts.sizes` | `{"part":"flat-washer","query":"M6"}` | Size IDs, dimensions, mounting options, editable modes and source URLs |
| `solidparts.insert` | `{"part":"flat-washer","size":"m6","mode":"model"}` | New component, bodies, feature IDs, editable status and parameter names |
| `call_command` | `{"id":"parameters.change","params":{"changes":{"SP1_Height":"2 mm"}}}` | Rebuilt geometry |

Read the actual parameter name from the insert result's `parameters.Height` before the last call. `SP1_Height` is an example. Check `editable` before editing. Both queries are read-only and support `limit` (1–256, default 20) and `offset`. Search accepts a category path and returns `matched_size` for exact designations. Insertion modes are `model`, `kit` and `tool`. Set `method` to `snapshot` for fixed geometry. For placement use `position: true`, `x`, `y`, `z` in millimeters, `axis` and `angle` in degrees.

Clients with only the core MCP tools can use `call_command` with `{"id":"plugin.tools","params":{"name":"solidparts.search"}}`. Take the current approval from the matching tool and use `{"id":"solidparts.search","params":{"approval":"<approval>","params":{"query":"ISO 4762"}}}`. Use the corresponding name and approval for sizes and insertion. The panel and form are for desktop interaction.

### Permissions and previews

The plugin builds the component with native parameter, configuration, timeline, appearance and placement commands. SolidCraft groups the snapshot command `component.insert_design` under **File**. The plugin passes the bundled document directly in memory. It requests no folder access and makes no network requests. The picker shows catalog pictures and creates geometry only on **Insert component**.

## Catalog updates

GitHub Actions checks the [published catalog](https://solidparts.io/data/catalog.json) hourly. Changes to that index or to the plugin source trigger a tested, versioned release. Each package contains a complete snapshot. The plugin never contacts a server from inside a design.

Keep SolidCraft's update checks enabled. When a new version appears in **Settings → Plugins**, choose **Update** and review the package. SolidCraft checks GitHub at startup and daily when enabled. An update requires confirmation. The [website](https://solidparts.io/) can have newer items between releases.

## Develop and test

The build uses Python 3.12, Pillow, zstandard, Rust 1.93.1 with the WebAssembly target and SolidCraft CLI 0.63.0. It locates `solidcraft-cli` on PATH or inside the macOS app. Set `SOLIDCRAFT_CLI` to override it. The Python package `solidcraft==0.63.0` supplies the headless CLI for CI.

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install Pillow zstandard
rustup target add wasm32-unknown-unknown
python3 -m unittest discover -s tools -p 'test_*.py'
python3 tools/build.py --version 1.0.1
cargo test --locked -p solidparts
python3 tools/mcp_smoke.py
```

The build downloads the catalog, checks its model archives, generates the dialog and size index, compiles the Wasm component and runs SolidCraft's checker and host tests. It verifies the final **dist/solidparts.zip** in a temporary plugins folder, including placement, undo, redo, independent washer dimensions and gear profile changes after reopening without the plugin. The MCP test starts a temporary headless server and verifies panel events, catalog queries, insertion and a measured parameter edit. The Rust tests read the generated catalog, so run them after building.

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
