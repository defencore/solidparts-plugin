//! An opt-in catalog revision is immutable. Dialog hooks cannot read files,
//! so retain just the menu changes in SolidCraft's per-plugin settings.
#[cfg(target_arch = "wasm32")]
use crate::craft::plugin::{files, user_storage};
use crate::{invalid, PluginError, Result};
use serde_json::{json, Value};

const BASE: &str = include_str!("../build/catalog.sha256");
type Page<'a> = (&'a str, &'a [(&'a str, &'a str)]);
pub(super) const GROUPS: &[Page] = include!("../build/groups.rs");

fn bad() -> PluginError {
    PluginError::Unsupported(
        "Catalog data missing or incompatible. Run SolidParts Sync again or disable sync.".into(),
    )
}

#[cfg(target_arch = "wasm32")]
fn hash(s: &str) -> bool {
    s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit())
}

pub(super) fn slug(s: &str) -> bool {
    !s.is_empty()
        && s.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

pub fn active() -> Result<Value> {
    #[cfg(target_arch = "wasm32")]
    if let Some(raw) = user_storage::get("catalog")? {
        let state: Value = serde_json::from_str(&raw).map_err(|_| bad())?;
        if state["base"] == BASE.trim() && state["revision"].as_str().is_some_and(hash) {
            return Ok(state);
        }
    }
    Ok(Value::Null)
}

#[cfg(target_arch = "wasm32")]
fn read(revision: &str, path: &str) -> Result<Vec<u8>> {
    if !hash(revision) {
        return Err(bad());
    }
    files::read_file("catalog", &format!("v2/{revision}/{path}")).map_err(|_| bad())
}

#[cfg(target_arch = "wasm32")]
pub fn status() -> Result<Value> {
    let state = active()?;
    Ok(json!({"revision":state["revision"].as_str().unwrap_or(""), "bundled":BASE.trim()}))
}

// The host allows 64 KiB for all settings and 10M instructions per dialog
// update. Keep only the family index on the hot path. Read one small page of
// sizes when the selected family has actually changed since the last release.
const PAGE_SIZE: usize = 5;

fn page_key(index: usize) -> String {
    format!("sizes.{}", index / PAGE_SIZE)
}

// Size IDs are slugs and mode flags are always three ASCII bytes. Factor
// repeated flags and the common label prefix out of each family's rows.
fn pack_sizes(rows: &[Value]) -> Result<Value> {
    let mut prefix = rows[0][1].as_str().ok_or_else(bad)?.to_owned();
    for row in rows {
        let title = row[1].as_str().ok_or_else(bad)?;
        while !title.starts_with(&prefix) {
            prefix.pop();
        }
    }
    let shared = rows.iter().all(|row| row[2] == rows[0][2]);
    let mut result = vec![
        if shared {
            rows[0][2].clone()
        } else {
            json!("")
        },
        json!(prefix),
    ];
    for row in rows {
        let flags = if shared {
            ""
        } else {
            row[2].as_str().ok_or_else(bad)?
        };
        let id = row[0].as_str().ok_or_else(bad)?;
        let label = &row[1].as_str().ok_or_else(bad)?[prefix.len()..];
        result.push(Value::String(format!("{flags}{id} {label}")));
    }
    Ok(Value::Array(result))
}

fn unpack_sizes(page: &Value, index: usize) -> Result<Value> {
    let rows = page[index % PAGE_SIZE]
        .as_array()
        .filter(|r| r.len() > 2)
        .ok_or_else(bad)?;
    let mode = rows[0].as_str().ok_or_else(bad)?;
    let prefix = rows[1].as_str().ok_or_else(bad)?;
    let mut result = Vec::with_capacity(rows.len() - 2);
    for entry in &rows[2..] {
        let entry = entry.as_str().ok_or_else(bad)?;
        let (flags, rest) = if mode.is_empty() {
            entry.split_at_checked(3).ok_or_else(bad)?
        } else {
            (mode, entry)
        };
        let (id, label) = rest.split_once(' ').ok_or_else(bad)?;
        result.push(json!([id, format!("{prefix}{label}"), flags]));
    }
    Ok(Value::Array(result))
}

fn delta(revision: &str, source: Value, base: &Value) -> Result<Value> {
    let mut changes = json!({});
    let mut fresh = 0;
    let mut sizes_by_family = Vec::new();
    let entries = source.as_object().ok_or_else(bad)?;
    if entries.is_empty() {
        return Err(bad());
    }
    for (id, family) in entries {
        let sizes = family[2].as_array().ok_or_else(bad)?;
        if !slug(id)
            || !family[0].is_string()
            || !family[1].is_string()
            || !(1..=256).contains(&sizes.len())
            || sizes.iter().any(|row| {
                !row[0].as_str().is_some_and(slug)
                    || !row[1].is_string()
                    || !row[2]
                        .as_str()
                        .is_some_and(|s| s.len() == 3 && s.bytes().all(|c| b"efa-".contains(&c)))
            })
        {
            return Err(bad());
        }
        if family != &base[id] {
            let index = sizes_by_family.len();
            sizes_by_family.push(pack_sizes(sizes)?);
            // Existing families already have an illustrated choice in the manifest.
            changes[id] = if base.get(id).is_none() {
                fresh += 1;
                json!([family[0], family[1], index])
            } else {
                json!([null, null, index])
            };
        }
    }
    // The hook cannot read files and has only 10M instructions. A page
    // mask avoids parsing and sorting up to thousands of removed slugs.
    let mut masks = json!({});
    for &(field, rows) in GROUPS {
        let mask: String = rows
            .iter()
            .map(|(id, _)| if entries.contains_key(*id) { '1' } else { '0' })
            .collect();
        if mask.contains('0') {
            masks[field] = json!(mask);
        }
    }
    let mut settings = json!({"catalog":{
        "base":BASE.trim(),"revision":revision,"changes":changes,"masks":masks
    }});
    for (page, rows) in sizes_by_family.chunks(PAGE_SIZE).enumerate() {
        settings[page_key(page * PAGE_SIZE)] = json!(rows);
    }
    // Replacing 127 keys plus one list and one file read uses 256 host calls.
    if settings.to_string().len() > 65536
        || settings.as_object().ok_or_else(bad)?.len() > 127
        || fresh > 256
    {
        return Err(PluginError::Unsupported(
            "Catalog has outgrown the local menu. Update the SolidParts plugin, then sync again."
                .into(),
        ));
    }
    Ok(settings)
}

#[cfg(target_arch = "wasm32")]
pub fn refresh(params: &Value) -> Result<Value> {
    let rev = params["revision"]
        .as_str()
        .ok_or_else(|| invalid("revision", "Missing revision."))?;
    // SolidCraft publishes these writes only on success. Remove stale pages
    // before writing a replacement so two revisions never share the quota.
    for key in user_storage::list()? {
        if key == "catalog" || key.starts_with("sizes.") {
            user_storage::remove(&key)?;
        }
    }
    if !rev.is_empty() {
        let source: Value = serde_json::from_slice(&read(rev, "menu.json")?).map_err(|_| bad())?;
        let base: Value = serde_json::from_slice(&crate::decompress(
            include_bytes!("../build/menu.zst"),
            300_000,
        )?)
        .map_err(|_| bad())?;
        let settings = delta(rev, source, &base)?;
        for (key, value) in settings.as_object().ok_or_else(bad)? {
            user_storage::set(key, &value.to_string())?;
        }
    }
    Ok(json!({"revision":rev}))
}

pub fn matches(group: &str, category: &str) -> bool {
    matches!(category, "" | "all")
        || group == category
        || group
            .strip_prefix(category)
            .is_some_and(|s| s.starts_with('/'))
}

// SolidCraft omits the hidden page fields. API calls always use "part".
pub fn part_field(params: &Value) -> &str {
    params
        .as_object()
        .and_then(|object| object.keys().find(|k| k.starts_with("part_")))
        .map_or("part", String::as_str)
}

fn arrivals<'a>(state: &'a Value, category: &'a str) -> impl Iterator<Item = (&'a str, &'a Value)> {
    let legacy = state["fresh"].is_array();
    state["changes"]
        .as_object()
        .into_iter()
        .flatten()
        .filter_map(move |(id, row)| {
            let id = id.as_str();
            // Older snapshots kept full metadata even for changed bundled parts.
            if legacy
                && crate::INDEX
                    .binary_search_by_key(&id, |(key, _)| *key)
                    .is_ok()
            {
                return None;
            }
            matches(row[1].as_str()?, category).then_some((id, &row[0]))
        })
}

pub fn id<'a>(params: &'a Value, state: &'a Value) -> Result<&'a str> {
    let part = params[part_field(params)]
        .as_str()
        .ok_or_else(|| invalid("part", "Choose a part."))?;
    if part != "__new" {
        return Ok(part);
    }
    params["fresh"]
        .as_str()
        .or_else(|| arrivals(state, "all").next().map(|(id, _)| id))
        .ok_or_else(|| invalid("fresh", "Choose a new part."))
}

// Preserve manifest order when narrowing a picture grid. Including an option
// filtered out by its category makes SolidCraft discard the entire patch.
pub fn picker(params: &Value, state: &Value) -> Result<Value> {
    let category = params["category"].as_str().unwrap_or("all");
    let field = part_field(params);
    let (_, rows) = GROUPS
        .iter()
        .find(|(key, _)| *key == field)
        .ok_or_else(bad)?;
    let mask = state["masks"][field].as_str().map(str::as_bytes);
    let mut allowed: Vec<_> = rows
        .iter()
        .enumerate()
        .filter_map(|(i, (id, g))| {
            (matches(g, category) && mask.is_none_or(|m| m.get(i) == Some(&b'1'))).then_some(*id)
        })
        .collect();
    let mut patch = json!({});
    let arrivals = arrivals(state, category);
    // A sync can remove every bundled part from this category. In that case
    // the only choice is New arrivals, so it needs its menu immediately.
    let count = if params[field] == "__new" || allowed.is_empty() {
        let choices: Vec<_> = arrivals
            .map(|(key, title)| json!({"const":key,"title":title}))
            .collect();
        let count = choices.len();
        if let Some(first) = choices.first() {
            patch["fresh"] = json!({"default":first["const"]});
            patch["fresh"]["choices"] = Value::Array(choices);
        }
        count
    } else {
        arrivals.count()
    };
    if count > 0 {
        allowed.push("__new");
    }
    patch[field] = json!({"choices":allowed});
    // After a category change the host still sends the old unfiltered
    // page default. It applies our default only to an untouched field.
    if let Some(first) = allowed.first() {
        if !params[field]
            .as_str()
            .is_some_and(|id| allowed.contains(&id))
        {
            patch[field]["default"] = json!(first);
        }
    } else {
        patch[field]["hint"] = json!("No parts on this page. Choose another category or page.");
    }
    if count > 0 && patch["fresh"].is_null() {
        patch[field]["hint"] = json!(format!("New arrivals · {count}. Search for “New” in Part."));
    }
    Ok(patch)
}

fn size_menu(row: &Value) -> Result<Value> {
    if row[2].is_array() {
        return Ok(row[2].clone());
    }
    #[cfg(target_arch = "wasm32")]
    {
        let index = crate::offset(&row[2])?;
        let raw = user_storage::get(&page_key(index))?.ok_or_else(bad)?;
        unpack_sizes(&serde_json::from_str(&raw).map_err(|_| bad())?, index)
    }
    #[cfg(not(target_arch = "wasm32"))]
    Err(bad())
}

pub fn changed(row: &Value, params: &Value) -> Result<(Value, Option<Value>)> {
    let menu = size_menu(row)?;
    let sizes = menu.as_array().filter(|s| !s.is_empty()).ok_or_else(bad)?;
    let choices: Vec<_> = sizes
        .iter()
        .map(|v| json!({"const":v[0],"title":v[1]}))
        .collect();
    let size = params["size"]
        .as_str()
        .or_else(|| choices[0]["const"].as_str())
        .ok_or_else(bad)?;
    let mut selected = json!({});
    if let Some(v) = sizes.iter().find(|v| v[0] == size) {
        for (mode, c) in ["model", "kit", "tool"]
            .into_iter()
            .zip(v[2].as_str().ok_or_else(bad)?.chars())
        {
            if c != '-' {
                selected[mode] = json!(true);
            }
            for (field, include) in [
                ("editable_modes", matches!(c, 'e' | 'a')),
                ("assembly_modes", c == 'a'),
            ] {
                if include {
                    if selected[field].is_null() {
                        selected[field] = json!([]);
                    }
                    selected[field].as_array_mut().unwrap().push(json!(mode));
                }
            }
        }
        return Ok((Value::Array(choices), Some(selected)));
    }
    Ok((Value::Array(choices), None))
}

pub fn catalog_file(path: &str) -> Result<Option<Vec<u8>>> {
    #[cfg(not(target_arch = "wasm32"))]
    let _ = path;
    #[cfg(target_arch = "wasm32")]
    if let Some(rev) = active()?["revision"].as_str() {
        return read(rev, path).map(Some);
    }
    Ok(None)
}

pub(super) fn available(state: &Value, part: &str) -> bool {
    if state["revision"].is_null() || state["changes"].get(part).is_some() {
        return true;
    }
    GROUPS.iter().any(|(field, rows)| {
        rows.iter()
            .position(|(id, _)| *id == part)
            .is_some_and(|i| {
                state["masks"][*field]
                    .as_str()
                    .is_none_or(|m| m.as_bytes().get(i) == Some(&b'1'))
            })
    })
}

pub fn rows(state: &Value, part: &str) -> Result<Option<Vec<Value>>> {
    let Some(rev) = state["revision"].as_str() else {
        return Ok(None);
    };
    if !slug(part) || !available(state, part) {
        return Err(invalid("part", "Unknown component."));
    }
    #[cfg(target_arch = "wasm32")]
    {
        let bytes = read(rev, &format!("parts-{part}.json"))?;
        serde_json::from_slice(&bytes).map(Some).map_err(|_| bad())
    }
    #[cfg(not(target_arch = "wasm32"))]
    {
        let _ = rev;
        Err(bad())
    }
}

#[cfg(target_arch = "wasm32")]
pub fn model(rev: &str, location: &Value) -> Result<String> {
    let digest = location[0].as_str().filter(|v| hash(v)).ok_or_else(bad)?;
    let count = location[1]
        .as_u64()
        .filter(|v| (1..=4).contains(v))
        .ok_or_else(bad)?;
    let mut bytes = Vec::new();
    for n in 0..count {
        bytes.extend(read(rev, &format!("objects/{digest}-{n}"))?);
    }
    String::from_utf8(bytes).map_err(|_| bad())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn each_page_supports_bundled_and_synced_selections() {
        let state = json!({"fresh":["test-new"], "changes":{"test-new":["New", "motion"]}});
        let mut seen = std::collections::BTreeSet::new();
        for &(field, rows) in GROUPS {
            for &(key, category) in rows {
                assert!(seen.insert(key), "duplicate part {key}");
                let params = json!({(field):key, "category":category});
                let fields = crate::dialog(&params).unwrap();
                assert!(fields[field]["choices"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|v| v == key));
                assert!(fields["size"]["default"].is_string());
            }
            let key = rows.last().unwrap().0;
            let mut params = json!({(field):key});
            let fields = crate::dialog(&params).unwrap();
            let choices = fields[field]["choices"].as_array().unwrap();
            assert_eq!(choices.len(), rows.len());
            assert_eq!(choices.last().unwrap(), key);
            assert_eq!(id(&params, &state).unwrap(), key);
            params[field] = json!("__new");
            let patch = picker(&params, &state).unwrap();
            let options = patch[field]["choices"].as_array().unwrap();
            assert!(options.len() <= 256);
            assert_eq!(options.last().unwrap(), "__new");
            assert_eq!(patch["fresh"]["default"], "test-new");
            assert_eq!(id(&params, &state).unwrap(), "test-new");
        }
        assert_eq!(seen.len(), crate::INDEX.len());
    }

    #[test]
    fn category_switch_uses_the_first_available_family_and_its_sizes() {
        for &(field, rows) in GROUPS {
            let first = rows[0].0;
            let Some(&(part, category)) = rows.iter().find(|(_, g)| !matches(rows[0].1, g)) else {
                continue;
            };
            let old = json!({(field):first, "category":category});
            let changed = crate::dialog(&old).unwrap();
            let direct = crate::dialog(&json!({(field):part,"category":category})).unwrap();
            assert_eq!(changed[field]["default"], part);
            assert_eq!(changed["size"], direct["size"]);
            assert!(direct[field].get("default").is_none());
            assert_eq!(id(&old, &json!({})).unwrap(), first);
        }
    }

    #[test]
    fn empty_page_defaults_to_arrivals_only_when_available() {
        let (field, rows) = GROUPS[0];
        let params = json!({(field):rows[0].0, "category":rows[0].1});
        let mut state = json!({"masks":{(field):"0".repeat(rows.len())}});
        let empty = picker(&params, &state).unwrap();
        assert!(empty[field].get("default").is_none());
        assert_eq!(empty[field]["choices"], json!([]));
        state["changes"] = json!({"new-family":["New part",rows[0].1,0]});
        let changes = picker(&params, &state).unwrap();
        assert_eq!(changes[field]["default"], "__new");
        assert_eq!(changes["fresh"]["default"], "new-family");
        assert_eq!(changes[field]["choices"], json!(["__new"]));
    }

    #[test]
    fn arrivals_hint_and_menu_follow_the_selected_category() {
        let state = json!({
            "fresh":["nut","pulley"],
            "changes":{"nut":["Nut","fastening/nuts"], "pulley":["Pulley","motion/pulleys"]},
            "masks":{"part": GROUPS[0].1.iter().map(|(id,_)|if *id=="ball-bearing" {'0'} else {'1'}).collect::<String>()}
        });
        let mut params = json!({"category":"motion", "part":"spur-gear"});
        let patch = picker(&params, &state).unwrap();
        assert!(patch["part"]["hint"].as_str().unwrap().contains("· 1."));
        assert!(patch["fresh"].is_null());
        assert!(patch["part"]["choices"]
            .as_array()
            .unwrap()
            .iter()
            .all(|v| v != "ball-bearing"));
        params["part"] = json!("__new");
        let patch = picker(&params, &state).unwrap();
        assert_eq!(patch["fresh"]["default"], "pulley");
        assert_eq!(
            patch["fresh"]["choices"],
            json!([{"const":"pulley","title":"Pulley"}])
        );
    }

    #[test]
    fn only_cache_menu_changes_and_validate_identifiers() {
        let family = json!(["Washer", "fastening/washers", [["m6", "M6", "e--"]]]);
        let old = json!({"old":family,"kept":family});
        let new = json!({"new":family,"kept":family});
        let settings = delta("rev", new, &old).unwrap();
        let state = &settings["catalog"];
        assert_eq!(
            state["changes"],
            json!({"new":["Washer","fastening/washers",0]})
        );
        assert_eq!(unpack_sizes(&settings[page_key(0)], 0).unwrap(), family[2]);
        assert!(!available(state, "old"));
        assert!(available(state, "new"));
        assert_eq!(state["masks"]["part"], "0".repeat(GROUPS[0].1.len()));
        assert!(delta("rev", json!({"../bad":family}), &old).is_err());
        assert!(
            picker(&json!({"category":"motion"}), state).unwrap()["part"]["choices"]
                .as_array()
                .unwrap()
                .iter()
                .all(|v| v != "__new")
        );
    }

    #[test]
    fn large_sync_keeps_sizes_and_modes_in_budget() {
        let mut old = json!({});
        let mut new = json!({});
        for n in 0..500 {
            let id = format!("part-family-{n:03}");
            let sizes: Vec<_> = (1..=5)
                .map(|i| {
                    json!([
                        format!("s{i}-16-28-4p5-10"),
                        format!("Bore {i} mm · Height 10 mm"),
                        "e--"
                    ])
                })
                .collect();
            new[&id] = json!([format!("Bearing block {n}"), "motion/bearings", sizes]);
            if n < 281 {
                old[&id] = new[&id].clone();
            }
        }
        let mixed = json!([["m6", "Ø6 · å", "e-a"], ["m8", "Ø6 · æ", "aff"]]);
        for n in 0..4 {
            new[format!("part-family-{n:03}")][2] = mixed.clone();
        }
        let settings = delta(&"f".repeat(64), new.clone(), &old).unwrap();
        let state = &settings["catalog"];
        assert_eq!(arrivals(state, "all").count(), 219);
        for (id, row) in state["changes"].as_object().unwrap() {
            let index = crate::offset(&row[2]).unwrap();
            let rows = unpack_sizes(&settings[page_key(index)], index).unwrap();
            assert_eq!(rows, new[id][2], "corrupt size menu for {id}");
        }
        assert!(unpack_sizes(&json!([["", "", "x"]]), 0).is_err());
    }
}
