# SolidParts for SolidCraft

Choose from **1,064 part families and 4,467 sizes** in [SolidParts](https://solidparts.io/). Insert a fastener, bearing or mechanism into SolidCraft, then adjust its dimensions in Parameters or ask an [MCP agent](#mcp-and-scripting) to do it. The bundled library works offline.

[Install](#install) · [Insert and edit](#insert-and-edit-a-part) · [Connect an agent](#connect-an-agent) · [Select by dimensions](#select-by-dimensions) · [Drive a mechanism](#drive-a-mechanism) · [Catalog updates](#catalog-updates)

![SolidParts in SolidCraft with All parts selected, 1,064 families and illustrated categories](assets/solidparts-categories.png)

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

![Insert an M6 × 20 mm socket head cap screw with parametric geometry alongside a planetary gear set](assets/solidparts-catalog.png)

Open **Parameters** in SolidCraft to change a dimension. Each insertion has a separate prefix. For example, insert two M3 × 6 mm socket head cap screws. Filter by `Length` and change only the second screw to `30 mm`. Here the two inputs are `SP1_Length` and `SP12_Length`. The numbers depend on the IDs in your design. You can also edit sketches and features in the timeline. Saving and reopening works without SolidParts.

![Two independently editable M3 screws in the same design with lengths of 6 and 30 mm](assets/solidparts-copies.png)

**Upgrading from 1.0.0** leaves existing objects unchanged. Reinsert a part with editable geometry to recover its parameters. Check placement and references before removing the old copy.

The plugin imports the selected size, formulas, parameter favorites and supported configuration rules. When rules need a configuration table and none exists, SolidCraft creates an empty Default row. For the original size table or motion studies, open the original `.sc` from [SolidParts](https://solidparts.io/).

**Mechanisms inserted with 1.0.5 or later** in Parametric mode keep their component hierarchy, native joints and motion links. Changing a gear ratio can now move the shafts as well as resize the gears. Assemblies inserted with earlier versions retain their original placements. To add the joints, reinsert the assembly and check its placement and references before removing the old copy.

## MCP and scripting

SolidParts uses SolidCraft's MCP server. Install and approve the [current plugin](https://github.com/defencore/solidparts-plugin/releases/latest) once in the profile the server uses. A separate SolidParts server or API key is unnecessary.

### Connect an agent

For a design open in the desktop app, enable **Preferences → Assistant → Agents through MCP → Let AI agents connect**. Use SolidCraft's **live** MCP connection. With the SolidCraft CLI on your PATH, preview the client setup with `solidcraft-cli mcp setup --live --dry-run`. Run `solidcraft-cli mcp setup --live --client cursor` to configure Cursor, replacing `cursor` with `claude-code`, `claude-desktop` or `opencode` as needed. Select the **solidcraft-live** server in the client.

For a separate headless design, a client that supports stdio MCP can use this configuration. The flag before `mcp` lets the CLI use the plugin approvals saved in the desktop profile.

```json
{
  "mcpServers": {
    "solidcraft": {
      "command": "solidcraft-cli",
      "args": ["--keep-plugin-approvals", "mcp", "--headless", "--structured"]
    }
  }
}
```

For a synced catalog in headless mode, add `--allow-path` followed by the absolute path of the approved SolidParts folder to the server arguments. The bundled catalog needs no additional path.

Restart the connection after installing or updating SolidParts. Check `tools/list` for `solidparts.describe` and `solidparts.configure`. In a multi-document session, confirm the target design before making changes. The headless example works in a separate document.

### Select by dimensions

> Find an editable bearing for an 8 mm shaft. The housing allows at most 22 mm outside diameter and the bearing must be 7 mm wide. Show the matching sizes before inserting anything.

Call `solidparts.match` with all three constraints in one request.

```json
{
  "category": "motion/bearings",
  "editable": true,
  "filters": {
    "Bore": "8 mm",
    "Outside diameter": {"unit": "mm", "max": 22},
    "Width": "7 mm"
  }
}
```

The candidates include `ball-bearing`, size `608`. Its `matched` fields give 8 × 22 × 7 mm. Use `solidparts.sizes` to compare closures, material and seat dimensions. Pass the chosen `part` and `size` to `solidparts.describe` or `solidparts.insert`. Set `require_editable` to `true` to prevent a fixed insertion.

- **Match one size.** All 1–12 filters must match the same variant. Limit the search to a `part` or `category`, or omit both to search the entire library.
- **Use catalog labels.** Take names from `options`, `specs` and `seat` in `solidparts.sizes`. Label case is ignored. Exact values preserve case and units, as in `"Thread":"M6"`.
- **Specify units for ranges.** Use inclusive `min`, `max` or both with `unit` set to `mm`, `deg`, `count` for plain numbers or `ratio` for values like `2:1`. Ranges skip compound dimensions and descriptive text.
- **Check the interface.** For a gear pair try `{"part":"spur-gear-pair","filters":{"Input bore":"8 mm","Ratio":"2:1","Center distance":{"unit":"mm","max":45}}}`. Where available, `shafts` in `sizes` maps each port to its bore parameter and lists the catalog shaft diameters.

These are nominal dimensions. Check tolerances, load ratings, running clearance and supplier drawings before choosing hardware.

### Inspect a mechanism before insertion

`solidparts.engineering` reads the catalog without changing the design. Look for `bom_lines` and `axis_count` in search results.

| Goal | Arguments for `solidparts.engineering` | Result |
| --- | --- | --- |
| See how a gripper works | `{"part":"rack-grip"}` | Operating principle, cycle phases, axis positions and three lines in the bill of materials |
| Preview a quarter cycle | `{"part":"rack-grip","cycle":25}` | `nominal_pose.axes` gives 12.566 mm of rack travel and hinge angles of −90° and +90° |
| List purchased components | `{"part":"cnc-mill-3","supply":"buy","limit":10}` | Direct purchase lines with quantities, size IDs and available order references |

The bill of materials is in `items`. Filter by `buy`, `make`, `quote` or `build`. Follow `next_offset` for more rows and query each `build` family separately for nested parts. Multiply nested quantities by the parent quantity. Verify any missing size before ordering. The list describes the stock assembly and does not track edits in your project.

To check the gripper in the design, insert `rack-grip` with `require_editable: true`. Call `solidparts.configure` with its component ID and `"changes":{"Cycle":25}`. Match the joint IDs and names in `joint.list` to compare actual values with the preview. The preview interpolates between catalog positions from 0 to 100% of the cycle. It cannot detect collisions or predict loads.

**Large assemblies.** SolidCraft limits how many commands a plugin can run per insertion. In 1.0.6, 20 large configurations insert as fixed geometry. Check `editable_modes` in `sizes` or `editable` in `describe` first. To access their full feature history, follow `source_url` and open the native model from SolidParts.

### Try a mechanism

> Find the planetary gear set in SolidParts. Show the supported ratios, insert the 18-tooth sun version, then set the ratio to 3.5 and the face width to 8 mm. Report the resulting sun and ring tooth counts.

Here is the same workflow as MCP calls. Use each tool name with the JSON arguments shown. Replace `1` with the **component** returned by insertion, even if the occurrence has another ID.

| Tool | Arguments | What to check |
| --- | --- | --- |
| `solidparts.categories` | `{}` | Browse top-level groups. Pass a returned `id` as `category` to drill down. |
| `solidparts.search` | `{"query":"planetary gear set","assembly":true}` | Find `planetary-gear-set`. The assembly filter follows the catalog classification across all categories. |
| `solidparts.sizes` | `{"part":"planetary-gear-set"}` | Select a size ID. Check `editable_modes` and `assembly_modes` for native support. |
| `solidparts.describe` | `{"part":"planetary-gear-set","size":"m1-s18-p18-r54"}` | Inspect inputs and formulas without inserting. `Ratio` accepts 4, 3.5, 3.2 or 3. |
| `solidparts.insert` | `{"part":"planetary-gear-set","size":"m1-s18-p18-r54","require_editable":true}` | Save the component ID. One insertion creates one independent set of parameters. |
| `solidparts.parameters` | `{"component":1}` | Read the current values, editable flags, units and exact names. |
| `solidparts.configure` | `{"component":1,"changes":{"Ratio":3.5,"FaceWidth":"8 mm"}}` | The rebuilt parameters include 24 sun teeth and 60 ring teeth. One Undo reverts both edits. |
| `solidparts.instances` | `{}` | Rediscover components after saving and reopening, including their part IDs, original sizes and occurrence IDs. |

The screenshot shows the result of the `solidparts.configure` call. SolidCraft lists the new inputs under **Key parameters** and the recalculated tooth counts under **Named**. All three planet centers move from 18 to 21 mm from the sun axis.

![SolidCraft Parameters after the MCP edit, with ratio 3.5, face width 8 mm, 24 sun teeth and 60 ring teeth](assets/solidparts-parameters.png)

For a single part, search for `ISO-4762 M6 × 20 mm` and use `matched_size` when present. To insert an M6 washer with a custom thickness and a 20 mm X offset in one call, pass the following arguments to `solidparts.insert`.

```json
{
  "part": "flat-washer",
  "size": "m6",
  "require_editable": true,
  "changes": {"Height": "2.5 mm"},
  "position": true,
  "x": 20
}
```

### Drive a mechanism

> Insert a module 1.5 spur gear pair with a 20-tooth pinion and a 40-tooth wheel. Change the ratio to 1.5, rotate the input by 30° and check the output rotation.

Inspect `joints` in `solidparts.describe` to find the movable joints before insertion. After insertion, `solidparts.insert`, `solidparts.parameters` and `solidparts.configure` include the corresponding joint IDs and SolidCraft names in `actual`. Use the returned **component ID** for dimension changes and the **joint ID** for motion. The IDs below are examples.

| Tool | Arguments | Expected result |
| --- | --- | --- |
| `solidparts.insert` | `{"part":"spur-gear-pair","size":"m1-5-z20-z40","require_editable":true}` | Find the joint marked `control: "input"` and its linked follower. |
| `solidparts.configure` | `{"component":1,"changes":{"Ratio":1.5}}` | The driven gear now has 30 teeth. The shafts move to 37.5 mm apart. |
| `call_command` | `{"id":"joint.drive","params":{"joint":7,"value":30}}` | SolidCraft sets the input joint to 30°. |
| `call_command` | `{"id":"joint.list","params":{}}` | Match the follower by ID. Its `values[0].value` is −20°. Check `errors` and `conflicts`. |

In an existing design, call `joint.list` first and match both the saved ID and the `actual` name before driving a joint. An empty `joints` list means there are no movable joints to drive.

- **`input`** — Use `joint.drive` with degrees for rotation or millimeters for sliding.
- **`linked`** — Move the input and read the follower's resulting position.
- **`parameter`** — Follow `expression` to an editable input and change it with `solidparts.configure`. Driving the joint directly would replace its formula.

### Editing rules for agents

- **Use local names.** Send `Height` or `Ratio` from a row with `editable: true`. The `actual` field gives the corresponding SolidCraft name. A second insertion has independent names. Occurrences of the same component share its values.
- **Preserve formulas.** Supply a number in the listed unit or a numeric string such as `"8 mm"`. Respect `allowed` when present. Calculated rows show an expression in `describe` and a live value in `parameters`. Unsupported inputs or a failed rebuild cancel the entire edit. Read the result before continuing.
- **Choose geometry explicitly.** Modes are `model`, `kit` and `tool`. Pass the same mode and size to `describe` and `insert`. Use `require_editable: true` to prevent a fixed fallback. A fixed `method: "snapshot"` has no adjustable inputs. Set `position: true` to use X/Y/Z offsets in mm, an `axis` and an `angle` in degrees.
- **Page through results.** For categories, search, match, engineering and sizes, pass `limit` (1–256, default 20) and follow `next_offset` as `offset` until absent. For instances the page scans up to 100 design components, so even an empty page can have a next offset. Use `{"category":"mechanisms","query":"Geneva drive"}` to search a particular branch.
- **Handle earlier designs.** Component bindings are saved by SolidParts 1.0.4 and later. Older insertions remain accessible through SolidCraft's Parameters panel or `parameters.list`. Check their existing names before using the host's `parameters.change` command. Avoid guessing a prefix.

With `--structured`, a successful plugin call returns its data in `structuredContent.result.result`. Check `isError` first. A complete stdio example with geometry checks is in [tools/mcp_smoke.py](tools/mcp_smoke.py).

If the client exposes only core tools, use `call_command` with `{"id":"plugin.tools","params":{"name":"solidparts.search"}}`. Read the matching entry's current approval and call `{"id":"solidparts.search","params":{"approval":"<approval>","params":{"query":"ISO 4762"}}}`. Repeat with the desired tool name and approval for each operation. `solidparts.status` reports bundled and active catalog hashes. An empty `revision` selects the bundled catalog. The desktop picker is `solidparts.pick`.

### Permissions and previews

The plugin uses native parameter, configuration, timeline, appearance, placement and joint commands. SolidCraft groups the snapshot command `component.insert_design` under **File**. The plugin passes a document in memory, reads synced data only from the approved catalog folder, and keeps the active revision and menu changes in its own settings. No plugin command accesses the network. Geometry is created only on **Insert**.

## Catalog updates

**Upgrading from 1.0.5 or earlier?** Update the plugin once to get the full library, including robotics and CNC. If you use Sync, replace the old client with the new release and restart your watcher. On macOS, rerun `--enable` if you use the login job. Earlier clients read a smaller compatibility index and cannot activate it in this version.

**SolidParts Sync** checks [solidparts.io](https://solidparts.io/data/library.json) for data changes independently of the installed plugin. SolidCraft 0.63 blocks network access from plugins, so the optional Python client runs outside SolidCraft. It needs Python 3.10 or later, the SolidCraft CLI and the approved plugin in the same user profile. It uses the Python standard library.

1. Install the current plugin once and grant read access to `~/SolidParts` as described above.
2. Download [solidparts-sync.pyz](https://github.com/defencore/solidparts-plugin/releases/latest/download/solidparts-sync.pyz) from the same release. Open a terminal in the folder where you saved it.
3. On macOS, run the following command once for hourly checks while logged in. It installs the reviewed client under `~/Library/Application Support/SolidParts` and registers the user LaunchAgent `io.solidparts.catalog`. You can close Terminal.

```sh
python3 solidparts-sync.pyz --enable
```

For a single check on any platform, run `python3 solidparts-sync.pyz`. Use `python3 solidparts-sync.pyz --watch` to check now and then hourly while the client is running. On Windows, use `py -3` in place of `python3`. For a different approved folder, append `--folder "/path/to/SolidParts"`.

**After a sync**, reopen the insert form. New sizes appear under their existing parts. New families appear under **Part → New arrivals** in matching categories and **All parts**. The host allows photos only on choices declared in the plugin package. New arrivals have a text selector until the next illustrated package. Category counts cover the packaged pictures. MCP search, dimensional matches, engineering data and insertion use the synced catalog. Existing components keep their saved parameter bindings across revisions.

Unchanged catalogs need only an index check. When the index changes, Sync reuses cached primary archives whose fingerprints still match the new index. It validates the model archives, stages a complete revision and asks the installed plugin to switch only after validation. Old revisions remain in the catalog folder. If a download fails, the previous catalog stays active. Sync never installs a plugin or grants permissions. The host allows up to 64 KiB of menu changes in user settings. If this fills up, update the illustrated plugin and run Sync again.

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
python3 tools/build.py --version 1.0.6
cargo test --locked -p solidparts
python3 tools/mcp_smoke.py
python3 tools/sync_smoke.py
```

The build downloads the catalog, checks its model archives, generates the dialog and size index, compiles the Wasm component and runs SolidCraft's checker and host tests. It verifies the final **dist/solidparts.zip** in a temporary plugins folder, including placement, undo, redo, independent washer dimensions and gear profile changes after reopening without the plugin. The MCP test enumerates the catalog and checks dimensional filters, bills of materials, predicted and measured robot motion, independent copies, gear spacing and rotation, pulley placement, failed edits, undo and reopening in a second headless session. The sync test runs the released zip application against two local catalog revisions and verifies recovery from a failed update. The Rust tests read the generated catalog, so run them after building.

For local development alongside [the catalog repository](https://github.com/defencore/solidparts), use its already built site or reuse the previous download.

```sh
python3 tools/build.py --site ../solidparts/dist
python3 tools/build.py --reuse
```

To check installation from the published GitHub URL in a temporary profile, run `python3 tools/smoke.py --url`. This keeps your regular plugin settings intact.

### Releases

The [workflow](.github/workflows/release.yml) runs tests on pull requests. On main, a successful build publishes a stable release with the installable `solidparts.zip` and the optional `solidparts-sync.pyz`. The release job checks GitHub's SHA-256 against the tested bytes before promoting the draft. Use **Run workflow** with **force** to refresh models or pictures that changed without a catalog index change.

The build validates the host's archive, image, component and dialog limits. A failed build leaves the previous release available. Models are grouped in independently compressed Zstandard frames so the plugin decodes only the selected block. The source repository contains the builder and plugin code. The generated catalog and models are distributed in release packages.

The workflow reads the index from solidparts.io and fetches catalog files from the site's last successful deployment commit. If GitHub cannot report the deployment, it checks the catalog on `main`. In either case every part model must match its fingerprint in the public index before packaging. Local builds and Sync still download directly from the site.

For a site checkout containing `variants.links`, the workflow restores the native `.sc` sizes before validating the published preview fingerprints. It uses only Python's standard library. The workflow pins the SHA-256 of the site's `tools/cad/variant_sources.py`. Review changes to that file and update the pin together with the site. The builder fetches missing CNC and robotics designs generated at deployment directly from the site and verifies them against the same public fingerprints. Older checkouts containing all sizes work without the helper. To reproduce the preparation locally from reviewed sources, run `python3 -I -B site-source/tools/cad/variant_sources.py --restore site-source/catalog` before using `tools/catalog.py --source-catalog site-source/catalog`.

### SolidCraft Workshop

For the first listing, a repository admin can open [Publish → List from GitHub](https://workshop.solidcraft.io/publish), enter `defencore/solidparts-plugin` and choose **Check repository**. The [Workshop manifest](solidcraft-workshop.json) points to the tested ZIP, cover and interface screenshots at the release tag. The optional sync client is distributed separately.

The release workflow updates the manifest version on `main` before tagging a new release. It uses a fast-forward update so a concurrent change to `main` stops publication. After the first listing, Workshop can pick up new releases automatically. See the [publishing guide](https://workshop.solidcraft.io/docs/publishing) for details.

### Sources

- Models and images come from [SolidParts](https://github.com/defencore/solidparts).
- [The WIT contract](wit/plugin.wit) is copied from [SolidCraft 0.63.0](https://github.com/tangency-labs/solidcraft/blob/v0.63.0/crates/craft-plugin/wit/plugin.wit) under the [Apache License 2.0](wit/LICENSE-APACHE).
- See the [SolidCraft plugin guide](https://docs.solidcraft.io/dev/plugins.html) for host capabilities and limitations.
