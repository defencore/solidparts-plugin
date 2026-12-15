//! Shared catalog queries for scripts and MCP clients.

use super::{damaged, family, invalid, offset, Result};
use serde_json::{json, Value};

const FAMILIES: &[u8] = include_bytes!("../build/search.json");
const SIZE_INDEX: &[u8] = include_bytes!("../build/sizes.json");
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
        .collect();
    Ok(json!({"total": total, "items": items}))
}

pub(super) fn search(params: &Value) -> Result<Value> {
    let query = text(params, "query")?.to_lowercase().replace('×', "x");
    let query = query.replace(" x ", "x");
    let category = text(params, "category")?;
    let prefix = format!("{category}/");
    let downloaded = crate::live::search_index()?;
    let families: Vec<(String, Value, Value)> =
        serde_json::from_slice(downloaded.as_deref().unwrap_or(FAMILIES)).map_err(|_| damaged())?;
    let mut rows = Vec::new();
    for (words, mut item, designations) in families {
        let path = item["category"].as_str().ok_or_else(damaged)?;
        if !matches!(category, "" | "all") && path != category && !path.starts_with(&prefix) {
            continue;
        }
        let mut matched_size = None;
        let matches = query.split_whitespace().all(|term| {
            if words.contains(term) {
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
        let index: Value = serde_json::from_slice(SIZE_INDEX).map_err(|_| damaged())?;
        let range = &index[part];
        let frame = SIZES
            .get(offset(&range[0])?..offset(&range[1])?)
            .ok_or_else(damaged)?;
        let mut bytes = Vec::with_capacity(offset(&range[2])?);
        ruzstd::decoding::FrameDecoder::new()
            .decode_all_to_vec(frame, &mut bytes)
            .map_err(|_| damaged())?;
        let mut variants: Value = serde_json::from_slice(&bytes).map_err(|_| damaged())?;
        let mut rows = Vec::new();
        // Reuse the exact IDs, display labels and ordering of the native size selector.
        for choice in item["choices"].as_array().ok_or_else(damaged)? {
            let id = choice["const"].as_str().ok_or_else(damaged)?;
            let title = choice["title"].as_str().ok_or_else(damaged)?;
            let mut row = variants.get_mut(id).ok_or_else(damaged)?.take();
            row["source_url"] = crate::record(&item["variants"][id])?["source_url"].take();
            row["id"] = json!(id);
            row["title"] = json!(title);
            rows.push(row);
        }
        rows
    };
    let query = text(params, "query")?.to_lowercase().replace('×', "x");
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
    fn exact_designations_can_prefill_the_size() {
        for (query, id, size) in [
            ("ISO4762 M6 × 30", "socket-head-cap", "m6-30"),
            ("608-2RS", "sealed-ball-bearing", "6082rs"),
        ] {
            let r = search(&json!({"query":query})).unwrap();
            assert!(r["items"]
                .as_array()
                .unwrap()
                .iter()
                .any(|i| i["id"] == id && i["matched_size"] == size));
        }
        for query in ["ISO4762", "ISO4762 M6"] {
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
        for query in ["m6-20", "M6 × 20", "m6x20"] {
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
