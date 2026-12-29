use axum::{Router, routing::get};
mod inventory;

async fn stock() -> String { inventory::read() }

fn main() {
    let _api: Router = Router::new().route("/stock", get(stock));
}
