//! Shared catalog queries for scripts and MCP clients.

use super::{damaged, decompress, family, invalid, Result};
use serde_json::{json, Value};
use std::collections::BTreeMap;

const FAMILIES: &[u8] = include_bytes!("../build/search.zst");
const CATEGORIES: &[u8] = include_bytes!("../build/categories.json");
type Frame = [usize; 3];
const FRAMES: &[(&str, Frame, Frame)] = include!("../build/frames.rs");
const ENGINEERING: &[u8] = include_bytes!("../build/engineering.bin");

fn frames(part: &str) -> Result<(&str, Frame, Frame)> {
    FRAMES
        .binary_search_by_key(&part, |row| row.0)
        .map(|index| FRAMES[index])
        .map_err(|_| invalid("part", "Unknown component."))
}

fn unpack(data: &[u8], [start, end, length]: Frame) -> Result<Value> {
    let bytes = decompress(data.get(start..end).ok_or_else(damaged)?, length)?;
    serde_json::from_slice(&bytes).map_err(|_| damaged())
}

fn index(path: &str, bundled: &[u8]) -> Result<Vec<u8>> {
    match crate::live::catalog_file(path)? {
        Some(bytes) => Ok(bytes),
        None => decompress(bundled, 768 * 1024),
    }
}

mod engineering;
#[cfg(target_arch = "wasm32")]
pub(super) use engineering::{engineering, selection};
const SIZES: &[u8] = include_bytes!("../build/sizes.bin");

fn text<'a>(params: &'a Value, key: &str) -> Result<&'a str> {
    match params.get(key) {
        None => Ok(""),
        Some(value) => value
            .as_str()
            .map(str::trim)
            .ok_or_else(|| invalid(key, "Expected text.")),
    }
}

fn page(params: &Value, rows: Vec<Value>) -> Result<Value> {
    page_with(params, rows, |row| row)
}

// Defer JSON construction until after pagination for broad dimensional matches.
fn page_with<T>(params: &Value, rows: Vec<T>, render: impl Fn(T) -> Value) -> Result<Value> {
    let limit = params
        .get("limit")
        .map_or(Some(20), Value::as_u64)
        .filter(|n| (1..=256).contains(n))
        .ok_or_else(|| invalid("limit", "Choose a page size between 1 and 256."))?;
    let start = params
        .get("offset")
        .map_or(Some(0), Value::as_u64)
        .ok_or_else(|| invalid("offset", "Choose a non-negative offset."))?;
    let total = rows.len();
    let items: Vec<_> = rows
        .into_iter()
        .skip(start.min(total as u64) as usize)
        .take(limit as usize)
        .map(render)
        .collect();
    let mut result = json!({"total": total, "items": items});
    if start.saturating_add(limit) < total as u64 {
        result["next_offset"] = json!(start + limit);
    }
    Ok(result)
}

type FamilyRow = (String, Value, Value);

fn families() -> Result<Vec<FamilyRow>> {
    serde_json::from_slice(&index("search.json", FAMILIES)?).map_err(|_| damaged())
}

pub(super) fn categories(params: &Value) -> Result<Value> {
    category_page(params, families()?)
}

fn category_page(params: &Value, families: Vec<FamilyRow>) -> Result<Value> {
    let category = match text(params, "category")? {
        "" | "all" => "all",
        path => path,
    };
    let prefix = if category == "all" {
        0
    } else {
        category.len() + 1
    };
    let names: BTreeMap<String, String> =
        serde_json::from_slice(CATEGORIES).map_err(|_| damaged())?;
    let name = |id: &str| match id {
        "all" => "All parts".to_owned(),
        _ => names.get(id).cloned().unwrap_or_else(|| {
            // A synced catalog may introduce paths after the plugin was built.
            let mut label = id.rsplit('/').next().unwrap_or(id).replace('-', " ");
            if let Some(initial) = label.get_mut(..1) {
                initial.make_ascii_uppercase();
            }
            label
        }),
    };
    // Build the tree from the same snapshot as search, including new and removed families.
    let mut branch = Vec::new();
    let mut children = BTreeMap::<&str, Vec<&Value>>::new();
    for (_, item, _) in &families {
        let path = item["category"].as_str().ok_or_else(damaged)?;
        if !crate::live::matches(path, category) {
            continue;
        }
        branch.push(item);
        if path != category {
            let child = path[prefix..].split('/').next().ok_or_else(damaged)?;
            children
                .entry(&path[..prefix + child.len()])
                .or_default()
                .push(item);
        }
    }
    let add_counts = |row: &mut Value, items: &[&Value]| -> Result<()> {
        let mut sizes = 0_u64;
        for item in items {
            sizes = sizes
                .checked_add(item["size_count"].as_u64().ok_or_else(damaged)?)
                .ok_or_else(damaged)?;
        }
        row["family_count"] = json!(items.len());
        row["size_count"] = json!(sizes);
        row["assembly_count"] = json!(items.iter().filter(|i| i["source"] == "Assembly").count());
        Ok(())
    };
    let mut rows = Vec::new();
    for (id, items) in children {
        let mut row = json!({
            "id": id, "name": name(id),
            "has_children": items.iter().any(|item| item["category"] != id),
        });
        add_counts(&mut row, &items)?;
        rows.push(row);
    }
    let mut result = page(params, rows)?;
    result["category"] = json!(category);
    result["name"] = json!(name(category));
    add_counts(&mut result, &branch)?;
    Ok(result)
}

fn normalize(input: &str) -> String {
    let text = input
        .to_lowercase()
        .replace('×', "x")
        .replace(',', ".")
        .replace("iso-", "iso")
        .replace("din-", "din");
    let digit = |c: char| c.is_ascii_digit();
    let mut result = String::new();
    for word in text.split_whitespace() {
        let word = word.trim_matches(['(', ')', '.', ':']);
        if word.is_empty() {
            continue;
        }
        let after_number = result.ends_with(digit);
        if after_number && word == "mm" {
            result.push_str(word);
            continue;
        }
        // Join M6 × 20, M6x 20 and M6 x20 without merging words such as "hex nuts".
        let before_dimension = after_number
            && word
                .strip_prefix(['x', 'х'])
                .is_some_and(|n| n.is_empty() || n.starts_with(digit));
        let after_dimension =
            word.starts_with(digit) && result.strip_suffix('x').is_some_and(|n| n.ends_with(digit));
        if !result.is_empty() && !before_dimension && !after_dimension {
            result.push(' ');
        }
        if before_dimension || word.starts_with(['m', 'м']) && word.contains(digit) {
            result.push_str(&word.replace('х', "x").replace('м', "m"));
        } else {
            result.push_str(word);
        }
    }
    result
}

pub(super) fn search(params: &Value) -> Result<Value> {
    let query = normalize(text(params, "query")?);
    let category = text(params, "category")?;
    let assembly = params
        .get("assembly")
        .map(|v| {
            v.as_bool()
                .ok_or_else(|| invalid("assembly", "Expected true or false."))
        })
        .transpose()?;
    let mut rows = Vec::new();
    for (words, mut item, designations) in families()? {
        let path = item["category"].as_str().ok_or_else(damaged)?;
        if !crate::live::matches(path, category)
            || assembly.is_some_and(|requested| requested != (item["source"] == "Assembly"))
        {
            continue;
        }
        let mut matched_size = None;
        let matches = query.split_whitespace().all(|term| {
            // M6x20 is a designation, but 80mm is itself a valid size ID.
            let term = term
                .strip_suffix("mm")
                .filter(|n| n.contains('x'))
                .unwrap_or(term);
            if words.contains(term)
                || term.strip_suffix('s').is_some_and(|singular| {
                    singular.len() >= 3
                        && singular.chars().all(|c| c.is_ascii_alphabetic())
                        && words.contains(singular)
                })
            {
                return true;
            }
            match designations[term].as_str() {
                Some(size) if matched_size.is_none() || matched_size == Some(size) => {
                    matched_size = Some(size);
                    true
                }
                // A partial designation such as M6 can narrow the family list,
                // but it must not silently choose a particular screw length.
                None if term.chars().any(|c| c.is_ascii_digit()) => designations
                    .as_object()
                    .is_some_and(|keys| keys.keys().any(|key| key.starts_with(term))),
                _ => false,
            }
        });
        if matches {
            if let Some(size) = matched_size {
                item["matched_size"] = json!(size);
            }
            rows.push(item);
        }
    }
    if !query.is_empty() {
        // Prefer exact family names over keyword matches, retaining catalog order for ties.
        rows.sort_by_key(|item| {
            item["id"] != query && item["name"].as_str().unwrap_or_default().to_lowercase() != query
        });
    }
    page(params, rows)
}

pub(super) fn sizes(params: &Value) -> Result<Value> {
    let part = text(params, "part")?;
    let mut rows = if let Some(live) = crate::live::rows(&crate::live::active()?, part)? {
        live.into_iter()
            .map(|mut row| row[0].take())
            .collect::<Vec<_>>()
    } else {
        let item = family(params)?;
        let mut variants = unpack(SIZES, frames(part)?.1)?;
        let mut rows = Vec::new();
        // Reuse the exact IDs, display labels and ordering of the native size selector.
        for choice in item["choices"].as_array().ok_or_else(damaged)? {
            let id = choice["const"].as_str().ok_or_else(damaged)?;
            let title = choice["title"].as_str().ok_or_else(damaged)?;
            let mut row = variants.get_mut(id).ok_or_else(damaged)?.take();
            row["source_url"] = crate::source_url(part, id);
            row["id"] = json!(id);
            row["title"] = json!(title);
            rows.push(row);
        }
        rows
    };
    let query = normalize(text(params, "query")?);
    if !query.is_empty() {
        rows.retain(|row| {
            let id = row["id"].as_str().unwrap_or_default();
            let label = row["title"]
                .as_str()
                .unwrap_or_default()
                .to_lowercase()
                .replace('×', "x");
            let compact = label.replace(' ', "");
            query
                .split_whitespace()
                .all(|word| id.contains(word) || label.contains(word) || compact.contains(word))
        });
    }
    let mut result = page(params, rows)?;
    result["part"] = json!(part);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn category_counts_and_pagination_agree_with_search() {
        let root = categories(&json!({"limit": 1})).unwrap();
        assert_eq!(root["family_count"], search(&json!({})).unwrap()["total"]);
        assert_eq!(
            root["assembly_count"],
            search(&json!({"assembly": true})).unwrap()["total"]
        );
        assert_eq!(root["items"].as_array().unwrap().len(), 1);
        assert_eq!(root["next_offset"], 1);
        let rest = categories(&json!({"category": "all", "offset": 1, "limit": 256})).unwrap();
        assert_eq!(root["total"], rest["total"]);
        assert_eq!(root["size_count"], rest["size_count"]);
        assert_ne!(root["items"][0]["id"], rest["items"][0]["id"]);
        assert!(rest.get("next_offset").is_none());

        let screws = categories(&json!({"category": "fastening/screws"})).unwrap();
        assert_eq!(screws["total"], 0);
        assert_eq!(screws["name"], "Screws & bolts");
        let rows = search(&json!({"category":"fastening/screws", "limit":256})).unwrap();
        assert_eq!(screws["family_count"], rows["total"]);
        let sizes: u64 = rows["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|item| item["size_count"].as_u64().unwrap())
            .sum();
        assert_eq!(screws["size_count"], sizes);
        assert!(categories(&json!({"category":false})).is_err());
    }

    #[test]
    fn synced_paths_can_be_new_or_nested() {
        let row = |path| {
            (
                String::new(),
                json!({
                    "category":path, "source":"Assembly", "size_count":2,
                }),
                Value::Null,
            )
        };
        let result = category_page(
            &json!({"category":"motion"}),
            vec![
                row("motion/new-drives"),
                row("motion/new-drives/subgroup"),
                row("motion-other/excluded"),
            ],
        )
        .unwrap();
        assert_eq!(result["total"], 1);
        assert_eq!(result["family_count"], 2);
        assert_eq!(
            result["items"][0],
            json!({
                "id":"motion/new-drives", "name":"New drives", "has_children":true,
                "family_count":2, "size_count":4, "assembly_count":2,
            })
        );
    }

    #[test]
    fn assembly_filter_combines_with_mechanism_path_and_localized_keywords() {
        let mut params =
            json!({"category":"mechanisms", "query":"мальтійський хрест", "assembly":true});
        let result = search(&params).unwrap();
        assert!(result["items"]
            .as_array()
            .unwrap()
            .iter()
            .any(|i| i["id"] == "geneva-drive"));
        params["assembly"] = json!(false);
        assert!(search(&params).unwrap()["items"]
            .as_array()
            .unwrap()
            .iter()
            .all(|item| item["source"] != "Assembly"));
        params["assembly"] = json!("false");
        assert!(search(&params).is_err());
    }

    #[test]
    fn exact_designations_can_prefill_the_size() {
        for (query, id, size) in [
            ("ISO4762 M6 × 30", "socket-head-cap", "m6-30"),
            ("ISO-4762 M6 × 20 mm", "socket-head-cap", "m6-20"),
            ("ISO-4762 М6х20 mm", "socket-head-cap", "m6-20"),
            ("pivot-lever 80 mm", "pivot-lever", "80mm"),
            (
                "Socket head cap screws, DIN-912 (M6x 20mm)",
                "socket-head-cap",
                "m6-20",
            ),
            ("608-2RS", "sealed-ball-bearing", "6082rs"),
        ] {
            let r = search(&json!({"query":query})).unwrap();
            assert!(r["items"]
                .as_array()
                .unwrap()
                .iter()
                .any(|i| i["id"] == id && i["matched_size"] == size));
        }
        for query in ["ISO4762", "ISO4762 M6", "ISO 4762 M6x2"] {
            let r = search(&json!({"query":query})).unwrap();
            assert!(r["items"]
                .as_array()
                .unwrap()
                .iter()
                .any(|i| i["id"] == "socket-head-cap" && i.get("matched_size").is_none()));
        }
    }

    #[test]
    fn family_search_filters_by_standard_keywords_and_category_path() {
        for query in [
            "ISO 4762",
            "iso4762",
            "DIN 912",
            "socket-head-cap",
            "Allen cap",
        ] {
            let result = search(&json!({"query":query, "category":"fastening"})).unwrap();
            assert!(
                result["items"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|row| row["id"] == "socket-head-cap"
                        && row["category"] == "fastening/screws"),
                "{query}"
            );
        }
        let result = search(&json!({"query":"ISO 4762", "category":"fastening/nuts"})).unwrap();
        assert_eq!(result["total"], 0);
        assert_eq!(
            search(&json!({"query":"Flat Washer"})).unwrap()["items"][0]["id"],
            "flat-washer"
        );
    }

    #[test]
    fn sizes_accept_designations_and_preserve_units() {
        for query in ["m6-20", "M6 × 20", "m6x20", "M6 х20 mm", "M6× 20mm"] {
            let page = sizes(&json!({"part":"socket-head-cap","query":query})).unwrap();
            let screw = &page["items"][0];
            assert_eq!(screw["id"], "m6-20");
            assert_eq!(screw["options"]["Length"], "20 mm");
            assert_eq!(screw["specs"]["Pitch"], "1 mm");
            assert_eq!(screw["seat"]["Clearance hole"], "6.6 mm");
            assert_eq!(
                screw["source_url"],
                "https://solidparts.io/#part=socket-head-cap&size=m6-20"
            );
            assert_eq!(screw["modes"], json!(["model", "kit", "tool"]));
        }
        assert!(sizes(&json!({"part":"absent"})).is_err());
    }

    #[test]
    fn every_listed_size_and_mode_has_matching_geometry() {
        let mut families = Vec::new();
        loop {
            let page = search(&json!({"limit": 256, "offset": families.len()})).unwrap();
            let rows = page["items"].as_array().unwrap();
            families.extend_from_slice(rows);
            if page["total"] == families.len() {
                break;
            }
            assert!(!rows.is_empty());
        }
        for row in families {
            let params = json!({"part": row["id"], "limit": 256});
            let choices = sizes(&params).unwrap();
            assert_eq!(choices["total"], row["size_count"]);
            let item = family(&params).unwrap();
            for size in choices["items"].as_array().unwrap() {
                let id = size["id"].as_str().unwrap();
                let record = crate::record(&item["variants"][id]).unwrap();
                let modes: Vec<_> = ["model", "kit", "tool"]
                    .into_iter()
                    .filter(|key| record[*key].is_array())
                    .collect();
                assert_eq!(size["modes"], json!(modes), "{} / {id}", row["id"]);
                assert_eq!(size["editable_modes"], record["editable_modes"]);
            }
        }
    }

    #[test]
    fn pagination_counts_before_slicing_and_rejects_invalid_inputs() {
        let all = search(&json!({"limit": 256})).unwrap();
        let second = search(&json!({"limit": 1, "offset": 1})).unwrap();
        assert_eq!(second["total"], all["total"]);
        assert_eq!(second["next_offset"], 2);
        assert_eq!(second["items"], json!([all["items"][1]]));
        assert_eq!(
            search(&json!({"offset":all["total"]})).unwrap()["items"],
            json!([])
        );
        for params in [
            json!({"limit": 0}),
            json!({"limit":257}),
            json!({"offset":-1}),
            json!({"query":42}),
        ] {
            assert!(search(&params).is_err());
        }
    }
}
