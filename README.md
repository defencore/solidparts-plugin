# SolidParts for SolidCraft

Browse [SolidParts](https://solidparts.io/) in SolidCraft and insert a component into the active design. The plugin includes native parts, assemblies, mounting tools and the catalog's original product renders. The entire library works offline after installation.

The SolidParts plugin and its bundled catalog are for personal use under `SolidCraft-Personal-Use`.

## Install

Use SolidCraft desktop 0.63.0 or later. In **Settings → Plugins → Install Plugin from URL**, paste the repository address.

```text
https://github.com/defencore/solidparts-plugin
```

Choose **Review package**, check that the publisher repository and plugin name match, then choose **Install**. When prompted for the `catalog` folder, create and select a dedicated **SolidParts** folder in your home directory. The plugin needs only read access to this folder. The bundled catalog works without running the sync client. SolidCraft calls the settings window **Preferences** on some platforms.

If your edition does not offer URL installation, download **solidparts.zip** from the [latest release](https://github.com/defencore/solidparts-plugin/releases/latest) and select **Install plugin**. The automatically generated GitHub source archives cannot be installed.

## Insert and edit a part

1. Open a design and choose **Model → Plugins → SolidParts**. The insert form opens directly.
2. Click **Category** for a searchable grid of illustrated categories, or leave **All parts** selected. If a category spans multiple pages, choose **Page**. Click **Part** to see product pictures and a larger preview. Search the current page by name or standard, for example `ISO 4762`. In large catalogs some related parts share a picture. Each has its own name and size list.
3. Choose the **Size**. Turn on **Show specs** for dimensions. Where available, choose the part, the part with its mounting tool, or the tool alone.
4. Keep **Geometry → Parametric** to edit dimensions later. **Fixed** embeds a snapshot.
5. For placement away from the active component's origin, enable **Set placement**. Enter offsets and an optional rotation about X, Y or Z. Turn off **Fit view** to keep the camera.
6. Choose **Insert**. One Undo removes the entire insertion.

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

Clients with only the core MCP tools can use `call_command` with `{"id":"plugin.tools","params":{"name":"solidparts.search"}}`. Take the current approval from the matching tool and use `{"id":"solidparts.search","params":{"approval":"<approval>","params":{"query":"ISO 4762"}}}`. Use the corresponding name and approval for sizes and insertion. Use `solidparts.status` to check the bundled and active revision hashes. An empty `revision` means the packaged catalog is active. The desktop picker is `solidparts.pick`.

### Permissions and previews

The plugin uses native parameter, configuration, timeline, appearance and placement commands. SolidCraft groups the snapshot command `component.insert_design` under **File**. The plugin passes a document in memory, reads synced data only from the approved catalog folder, and keeps the active revision and menu changes in its own settings. No plugin command accesses the network. Geometry is created only on **Insert**.

## Catalog updates

**SolidParts Sync** checks [solidparts.io](https://solidparts.io/data/catalog.json) for data changes independently of the installed plugin. SolidCraft 0.63 blocks network access from plugins, so the optional Python client runs outside SolidCraft. It needs Python 3.10 or later, the SolidCraft CLI and the approved plugin in the same user profile. It uses the Python standard library.

1. Install the current plugin once and grant read access to `~/SolidParts` as described above.
2. Download [solidparts-sync.pyz](https://github.com/defencore/solidparts-plugin/releases/latest/download/solidparts-sync.pyz) from the same release. Open a terminal in the folder where you saved it.
3. On macOS, run the following command once for hourly checks while logged in. It installs the reviewed client under `~/Library/Application Support/SolidParts` and registers the user LaunchAgent `io.solidparts.catalog`. You can close Terminal.

```sh
python3 solidparts-sync.pyz --enable
```

For a single check on any platform, run `python3 solidparts-sync.pyz`. Use `python3 solidparts-sync.pyz --watch` to check now and then hourly while the client is running. On Windows, use `py -3` in place of `python3`. For a different approved folder, append `--folder "/path/to/SolidParts"`.

**After a sync**, reopen the insert form. New sizes appear under their existing parts. New families appear under **Part → New arrivals** in matching categories and **All parts**. The host allows photos only on choices declared in the plugin package. New arrivals have a text selector until the next illustrated package. Category counts cover the packaged pictures. MCP search, sizes and insertion immediately use the synced IDs.

Unchanged catalogs need only an index check. When the index changes, Sync validates the model archives, stages a complete revision and asks the installed plugin to switch only after validation. Old revisions remain in the catalog folder. If a download fails, the previous catalog stays active. Sync never installs a plugin or grants permissions. The host allows up to 64 KiB of menu changes in user settings. If this fills up, update the illustrated plugin and run Sync again.

To return to the bundled catalog, stop any running `--watch` process and run `python3 solidparts-sync.pyz --disable`. This also removes the optional macOS login job. Existing designs and downloaded models remain intact.

Plugin code and packaged photos still use **Settings → Plugins → Update**. The release workflow refreshes the bundled catalog on code changes and checks monthly for an updated offline snapshot.

## Develop and test

The build uses Python 3.12, Pillow, zstandard, Rust 1.93.1 with the WebAssembly target and SolidCraft CLI 0.63.0. It locates `solidcraft-cli` on PATH or inside the macOS app. Set `SOLIDCRAFT_CLI` to override it. The Python package `solidcraft==0.63.0` supplies the headless CLI for CI.

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install Pillow zstandard
rustup target add wasm32-unknown-unknown
python3 -m unittest discover -s tools -p 'test_*.py'
python3 tools/build.py --version 1.0.2
cargo test --locked -p solidparts
python3 tools/mcp_smoke.py
python3 tools/sync_smoke.py
```

The build downloads the catalog, checks its model archives, generates the dialog and size index, compiles the Wasm component and runs SolidCraft's checker and host tests. It verifies the final **dist/solidparts.zip** in a temporary plugins folder, including placement, undo, redo, independent washer dimensions and gear profile changes after reopening without the plugin. The MCP test starts a temporary headless server and verifies catalog queries, insertion and a measured parameter edit. The sync test runs the released zip application against two local catalog revisions and verifies recovery from a failed update. The Rust tests read the generated catalog, so run them after building.

For local development alongside [the catalog repository](https://github.com/defencore/solidparts), use its already built site or reuse the previous download.

```sh
python3 tools/build.py --site ../solidparts/dist
python3 tools/build.py --reuse
```

To check installation from the published GitHub URL in a temporary profile, run `python3 tools/smoke.py --url`. This keeps your regular plugin settings intact.

### Releases

The [workflow](.github/workflows/release.yml) runs tests on pull requests. On main, a successful build publishes a stable release with the installable `solidparts.zip` and the optional `solidparts-sync.pyz`. The release job checks GitHub's SHA-256 against the tested bytes before promoting the draft. Use **Run workflow** with **force** to refresh models or pictures that changed without a catalog index change.

The build validates the host's archive, image, component and dialog limits. A failed build leaves the previous release available. Models are grouped in independently compressed Zstandard frames so the plugin decodes only the selected block. The source repository contains the builder and plugin code. The generated catalog and models are distributed in release packages.

The workflow reads the index from solidparts.io and fetches catalog files from the site's last successful deployment commit. It verifies each part model against the fingerprint in the public index before packaging. Local builds and Sync still download directly from the site.

### SolidCraft Workshop

For the first listing, a repository admin can open [Publish → List from GitHub](https://workshop.solidcraft.io/publish), enter `defencore/solidparts-plugin` and choose **Check repository**. The [Workshop manifest](solidcraft-workshop.json) points to the tested ZIP and the cover at the release tag. The optional sync client is distributed separately.

The release workflow updates the manifest version on `main` before tagging a new release. It uses a fast-forward update so a concurrent change to `main` stops publication. After the first listing, Workshop can pick up new releases automatically. See the [publishing guide](https://workshop.solidcraft.io/docs/publishing) for details.

### Sources

- Models and images come from [SolidParts](https://github.com/defencore/solidparts).
- [The WIT contract](wit/plugin.wit) is copied from [SolidCraft 0.63.0](https://github.com/tangency-labs/solidcraft/blob/v0.63.0/crates/craft-plugin/wit/plugin.wit) under the [Apache License 2.0](wit/LICENSE-APACHE).
- See the [SolidCraft plugin guide](https://docs.solidcraft.io/dev/plugins.html) for host capabilities and limitations.
