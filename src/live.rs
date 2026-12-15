//! An opt-in catalog revision is immutable. Dialog hooks cannot read files,
//! so retain just the menu changes in SolidCraft's per-plugin settings.
#[cfg(target_arch = "wasm32")]
use crate::craft::plugin::{files, user_storage};
use crate::{invalid, PluginError, Result};
use serde_json::{json, Value};

const BASE: &str = include_str!("../build/catalog.sha256");
const GROUPS: &str = include_str!("../build/groups.json");
type Pages<'a> = std::collections::BTreeMap<&'a str, Vec<(&'a str, &'a str)>>;

fn bad() -> PluginError {
    PluginError::Unsupported(
        "Catalog data missing or incompatible. Run SolidParts Sync again or disable sync.".into(),
    )
}

#[cfg(target_arch = "wasm32")]
fn hash(s: &str) -> bool {
    s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit())
}

fn slug(s: &str) -> bool {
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
    files::read_file("catalog", &format!("v1/{revision}/{path}")).map_err(|_| bad())
}

#[cfg(target_arch = "wasm32")]
pub fn status() -> Result<Value> {
    let state = active()?;
    Ok(json!({"revision":state["revision"].as_str().unwrap_or(""), "bundled":BASE.trim()}))
}

fn delta(revision: &str, source: Value, base: &Value) -> Result<Value> {
    let mut changes = json!({});
    let mut absent = Vec::new();
    let mut fresh = Vec::new();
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
        if base.get(id).is_none() {
            fresh.push(id);
        }
        if family != &base[id] {
            changes[id] = family.clone();
        }
    }
    for id in base.as_object().ok_or_else(bad)?.keys() {
        if !entries.contains_key(id) {
            absent.push(id);
        }
    }
    let state = json!({"base":BASE.trim(),"revision":revision,"changes":changes,"absent":absent,"fresh":fresh});
    if state.to_string().len() > 65000 || fresh.len() > 256 {
        return Err(PluginError::Unsupported(
            "Catalog has outgrown the local menu. Update the SolidParts plugin, then sync again."
                .into(),
        ));
    }
    Ok(state)
}

#[cfg(target_arch = "wasm32")]
pub fn refresh(params: &Value) -> Result<Value> {
    let rev = params["revision"]
        .as_str()
        .ok_or_else(|| invalid("revision", "Missing revision."))?;
    if rev.is_empty() {
        user_storage::remove("catalog")?;
    } else {
        let source: Value = serde_json::from_slice(&read(rev, "menu.json")?).map_err(|_| bad())?;
        let base: Value =
            serde_json::from_slice(include_bytes!("../build/menu.json")).map_err(|_| bad())?;
        let state = delta(rev, source, &base)?;
        user_storage::set("catalog", &state.to_string())?;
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

pub fn id<'a>(params: &'a Value, state: &'a Value) -> Result<&'a str> {
    let part = params[part_field(params)]
        .as_str()
        .ok_or_else(|| invalid("part", "Choose a part."))?;
    if part != "__new" {
        return Ok(part);
    }
    params["fresh"]
        .as_str()
        .or_else(|| state["fresh"][0].as_str())
        .ok_or_else(|| invalid("fresh", "Choose a new part."))
}

// Preserve manifest order when narrowing a picture grid. Including an option
// filtered out by its category makes SolidCraft discard the entire patch.
pub fn picker(params: &Value, state: &Value) -> Result<Value> {
    let category = params["category"].as_str().unwrap_or("all");
    let field = part_field(params);
    let groups: Pages = serde_json::from_str(GROUPS).map_err(|_| bad())?;
    let mut allowed: Vec<_> = groups
        .get(field)
        .ok_or_else(bad)?
        .iter()
        .filter_map(|(id, g)| {
            let missing = state["absent"]
                .as_array()
                .is_some_and(|items| items.iter().any(|i| i == id));
            (matches(g, category) && !missing).then_some(*id)
        })
        .collect();
    let mut patch = json!({});
    let arrivals: Vec<_> = state["fresh"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|v| {
            let key = v.as_str()?;
            let data = &state["changes"][key];
            matches(data[1].as_str()?, category).then(|| json!({"const":key,"title":data[0]}))
        })
        .collect();
    if !arrivals.is_empty() {
        allowed.push("__new");
        if params[field] == "__new" {
            patch["fresh"] = json!({"choices":arrivals,"default":arrivals[0]["const"]});
        }
    }
    patch[field] = json!({"choices":allowed});
    if !arrivals.is_empty() && params[field] != "__new" {
        patch[field]["hint"] = json!(format!(
            "New arrivals · {}. Search for “New” in Part.",
            arrivals.len()
        ));
    }
    Ok(patch)
}

pub fn changed(row: &Value, params: &Value) -> Result<(Value, Option<Value>)> {
    let sizes = row[2].as_array().ok_or_else(bad)?;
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
        return Ok((json!(choices), Some(selected)));
    }
    Ok((json!(choices), None))
}

pub fn search_index() -> Result<Option<Vec<u8>>> {
    #[cfg(target_arch = "wasm32")]
    if let Some(rev) = active()?["revision"].as_str() {
        return read(rev, "search.json").map(Some);
    }
    Ok(None)
}

pub fn rows(state: &Value, part: &str) -> Result<Option<Vec<Value>>> {
    let Some(rev) = state["revision"].as_str() else {
        return Ok(None);
    };
    if !slug(part)
        || state["absent"]
            .as_array()
            .is_some_and(|ids| ids.iter().any(|id| id == part))
    {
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
        let pages: Pages = serde_json::from_str(GROUPS).unwrap();
        let state = json!({"fresh":["test-new"], "changes":{"test-new":["New", "motion"]}});
        for (field, rows) in pages {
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
    }

    #[test]
    fn only_cache_menu_changes_and_validate_identifiers() {
        let family = json!(["Washer", "fastening/washers", [["m6", "M6", "e--"]]]);
        let old = json!({"old":family,"kept":family});
        let new = json!({"new":family,"kept":family});
        let state = delta("rev", new, &old).unwrap();
        assert_eq!(state["changes"], json!({"new":family}));
        assert_eq!(state["fresh"], json!(["new"]));
        assert_eq!(state["absent"], json!(["old"]));
        assert!(delta("rev", json!({"../bad":family}), &old).is_err());
        assert!(
            picker(&json!({"category":"motion"}), &state).unwrap()["part"]["choices"]
                .as_array()
                .unwrap()
                .iter()
                .all(|v| v != "__new")
        );
    }
}
