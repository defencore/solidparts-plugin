//! Browsing changes only the dock. The normal insert form owns all design edits.
#![cfg(target_arch = "wasm32")]

use super::craft::plugin::{
    forms,
    types::{Datum, Value as Cell},
    ui::{self, EventKind, UiEvent},
};
use super::{damaged, family, invalid, search, variant, Result, SolidParts};
use serde_json::{json, Value};

const PANEL: &str = "catalog";

fn populate(query: &str) -> Result<()> {
    let result = search(&json!({"query": query, "limit": 256}))?;
    let rows = result["items"].as_array().ok_or_else(damaged)?;
    // Echo the exact draft to acknowledge edits, including clearing the field.
    let mut updates = vec![Datum {
        path: "/filter/query".into(),
        value: Cell::Text(query.into()),
    }];
    for (i, row) in rows.iter().enumerate() {
        let id = row["id"].as_str().ok_or_else(damaged)?;
        let name = row["name"].as_str().ok_or_else(damaged)?;
        let title = match row["standard"].as_str() {
            Some(standard) if !standard.is_empty() => format!("{name} · {standard}"),
            _ => name.to_owned(),
        };
        let (key, title) = match row["matched_size"].as_str() {
            Some(size) => (
                format!("{id}/{size}"),
                format!("{title} · {}", size.to_uppercase()),
            ),
            None => (id.to_owned(), title),
        };
        // Numeric keys retain the search ranking. The row ID stays stable across filters.
        updates.push(Datum {
            path: format!("/parts/{i}/id"),
            value: Cell::Text(key),
        });
        updates.push(Datum {
            path: format!("/parts/{i}/name"),
            value: Cell::Text(title),
        });
    }
    // set_data merges cells, so remove previous matches when narrowing a search.
    ui::clear_data(PANEL)?;
    ui::set_data(PANEL, &updates)
}

pub(super) fn run(entry: &str, _params: &Value) -> Result<Value> {
    match entry {
        "browse" => {
            populate("")?;
            ui::show_panel(PANEL, true)?;
            Ok(json!({"panel": PANEL}))
        }
        // Only the host's typed UI event can trigger a form request.
        "panel" => Ok(json!({})),
        _ => Err(invalid("entry", "Unknown SolidParts command.")),
    }
}

impl super::exports::craft::plugin::ui_provider::Guest for SolidParts {
    fn describe() -> ui::Declarations {
        use ui::Widget;
        // The host compares this tree to the approved layout from tools/panel.py.
        let widgets = [
            Widget::Group(vec![1, 2, 3]),
            Widget::Form(ui::FormSpec {
                bind: "/filter".into(),
                fields: vec![ui::Field {
                    key: "query".into(),
                    label: "Search".into(),
                    kind: ui::FieldKind::Text,
                    choices: vec![],
                    on_change: Some("panel".into()),
                }],
            }),
            Widget::Button(ui::ButtonSpec {
                label: "Pictures".into(),
                icon: None,
                entry: "panel".into(),
            }),
            Widget::Table(ui::TableSpec {
                bind: "/parts".into(),
                row_id: "id".into(),
                columns: vec![ui::Column {
                    key: "name".into(),
                    label: "Choose a component".into(),
                    unit: None,
                }],
                select: ui::SelectionMode::Single,
                on_select: Some("panel".into()),
                on_edit: None,
            }),
        ];
        ui::Declarations {
            ui_version: 1,
            panels: vec![ui::PanelSpec {
                id: PANEL.into(),
                title: "Catalog".into(),
                zones: vec![ui::DockZone::Left, ui::DockZone::Right],
                layout: ui::Layout {
                    root: 0,
                    nodes: widgets
                        .into_iter()
                        .map(|widget| ui::Node { widget })
                        .collect(),
                },
            }],
            workspaces: vec![],
        }
    }

    fn on_event(event: UiEvent) -> Result<()> {
        match (event.event, event.path.as_str()) {
            (EventKind::Change, "/filter/query") => match event.value {
                Some(Cell::Text(query)) => populate(&query),
                _ => Err(invalid("query", "Enter a search term.")),
            },
            (EventKind::Press, "panel") => forms::open("insert", "{}"),
            (EventKind::Select, "/parts") => {
                let key = event
                    .row
                    .ok_or_else(|| invalid("part", "Select a component."))?;
                let mut params = json!({"category": "all", "part": key});
                if let Some((part, size)) = key.split_once('/') {
                    params["part"] = json!(part);
                    params["size"] = json!(size);
                }
                variant(&family(&params)?, &params)?;
                forms::open("insert", &params.to_string())
            }
            _ => Err(invalid("event", "Unknown catalog action.")),
        }
    }

    fn on_enter(_: String) -> Result<()> {
        Ok(())
    }

    fn on_exit(_: String) -> Result<()> {
        Ok(())
    }
}
