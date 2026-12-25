//! Private, opt-in manual probe. Not part of the generic controller API router.
use std::sync::Arc;

use axum::Router;
use axum::extract::{DefaultBodyLimit, State};
use axum::http::{HeaderMap, StatusCode};
use axum::routing::post;
use glowmote_control::{Controller, Radio};
use glowmote_core::static_drawing::StaticDrawing;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{ApiError, Args, Reply, reply};

pub const TOKEN_ENV: &str = "GLOWMOTE_DEFERRED_TOKEN";
const TOKEN_HEADER: &str = "x-rgb-probe";

struct Private<R: Radio> {
    controller: Arc<Controller<R>>,
    token: Arc<str>,
}
impl<R: Radio> Clone for Private<R> {
    fn clone(&self) -> Self {
        Self {
            controller: self.controller.clone(),
            token: self.token.clone(),
        }
    }
}

fn empty_object(value: &Value) -> Result<(), ApiError> {
    if !value.as_object().is_some_and(serde_json::Map::is_empty) {
        return Err(ApiError(
            StatusCode::BAD_REQUEST,
            "expected exactly an empty JSON object".into(),
        ));
    }
    Ok(())
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Pattern {
    groups: u8,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NativeReturn {
    style: u8,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AccentAudition {
    dark: u8,
    hold_ms: u16,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AccentShortAudition { dark:u8 }
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MusicAccent {id:u64,before:Vec<(u16,[u8;3])>,dark:u8,target_ms:u16}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Prepare {
    id: u64,
    deadline_ms: u16,
    brightness: u8,
    before: Vec<(u16, u8)>,
    after: Vec<(u16, u8)>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ticket {
    id: u64,
}

pub fn valid_token(token: &str) -> bool {
    token.len() == 64
        && token
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

pub fn router<R: Radio>(controller: Arc<Controller<R>>, token: String) -> Router {
    assert!(valid_token(&token), "invalid private capability format");
    Router::new()
        .route("/api/diy_deferred_probe", post(probe::<R>))
        .route("/api/diy_deferred_abort", post(abort::<R>))
        .route("/api/diy_deferred_pattern_probe", post(pattern::<R>))
        .route("/api/native_return_probe", post(native_return::<R>))
        .route("/api/accent_audition", post(accent_audition::<R>))
        .route("/api/accent_short_audition", post(accent_short_audition::<R>))
        .route("/api/music_accent_begin", post(music_accent_begin::<R>))
        .route("/api/music_accent_den", post(music_accent_den::<R>))
        .route("/api/music_accent_fire", post(music_accent_fire::<R>))
        .route("/api/music_accent_abort_wait", post(music_accent_abort_wait::<R>))
        .layer(DefaultBodyLimit::max(1024))
        .with_state(Private {
            controller,
            token: Arc::from(token),
        })
}

fn authorized(headers: &HeaderMap, token: &str) -> Result<(), ApiError> {
    let same = headers.get(TOKEN_HEADER).is_some_and(|v| {
        let supplied = v.as_bytes();
        supplied.len() == token.len()
            && supplied
                .iter()
                .zip(token.bytes())
                .fold(0u8, |diff, (a, b)| diff | (*a ^ b))
                == 0
    });
    if !same {
        return Err(ApiError(
            StatusCode::FORBIDDEN,
            "private drawing probe not authorized".into(),
        ));
    }
    Ok(())
}

async fn probe<R: Radio>(
    State(p): State<Private<R>>,
    headers: HeaderMap,
    Args(body): Args<Value>,
) -> Reply {
    authorized(&headers, &p.token)?;
    empty_object(&body)?;
    reply(p.controller.diy_deferred_probe().await)
}

async fn abort<R: Radio>(
    State(p): State<Private<R>>,
    headers: HeaderMap,
    Args(body): Args<Value>,
) -> Reply {
    authorized(&headers, &p.token)?;
    empty_object(&body)?;
    Ok(axum::Json(
        json!({"ok":{"outcome":p.controller.abort_deferred_probe()}}),
    ))
}

async fn pattern<R: Radio>(
    State(p): State<Private<R>>,
    headers: HeaderMap,
    Args(body): Args<Pattern>,
) -> Reply {
    authorized(&headers, &p.token)?;
    reply(p.controller.diy_pattern_probe(body.groups).await)
}
async fn native_return<R: Radio>(State(p): State<Private<R>>,
    headers: HeaderMap, Args(body): Args<NativeReturn>) -> Reply {
    authorized(&headers, &p.token)?;
    reply(p.controller.native_return_probe(body.style).await)
}

async fn accent_audition<R:Radio>(State(p):State<Private<R>>,headers:HeaderMap,Args(body):Args<AccentAudition>)->Reply {
    authorized(&headers,&p.token)?;
    reply(p.controller.accent_audition(body.dark,body.hold_ms).await)
}

async fn accent_short_audition<R:Radio>(State(p):State<Private<R>>,headers:HeaderMap,Args(body):Args<AccentShortAudition>)->Reply {
    authorized(&headers,&p.token)?;
    reply(p.controller.accent_short_audition(body.dark).await)
}

async fn music_accent_begin<R:Radio>(State(p):State<Private<R>>,headers:HeaderMap,Args(body):Args<MusicAccent>)->Reply{
    authorized(&headers,&p.token)?;
    let before=glowmote_core::static_drawing::AccentBefore::new(&body.before)
       .map_err(|e|ApiError(StatusCode::BAD_REQUEST,e.into()))?;
    reply(p.controller.music_accent_begin(body.id,before,body.dark,body.target_ms).await)
}
async fn music_accent_den<R:Radio>(State(p):State<Private<R>>,headers:HeaderMap,Args(body):Args<Ticket>)->Reply{
    authorized(&headers,&p.token)?;reply(p.controller.music_accent_den(body.id).await)
}
async fn music_accent_fire<R:Radio>(State(p):State<Private<R>>,headers:HeaderMap,Args(body):Args<Ticket>)->Reply{
    authorized(&headers,&p.token)?;reply(p.controller.music_accent_fire(body.id).await)
}

async fn music_accent_abort_wait<R:Radio>(State(p):State<Private<R>>,headers:HeaderMap,Args(body):Args<Ticket>)->Reply{
    authorized(&headers,&p.token)?;reply(p.controller.music_accent_abort_wait(body.id).await)
}

/// Deliberately not part of the default manual capability. The experimental
/// scheduler must pass independent acceptance before opting in.
pub fn timed_router<R: Radio>(controller: Arc<Controller<R>>, token: String) -> Router {
    assert!(valid_token(&token));
    Router::new()
        .route("/api/diy_timed_prepare", post(prepare::<R>))
        .route("/api/diy_timed_reveal", post(reveal::<R>))
        .route("/api/diy_timed_abort", post(abort_timed::<R>))
        .layer(DefaultBodyLimit::max(1024))
        .with_state(Private {
            controller,
            token: Arc::from(token),
        })
}
async fn prepare<R: Radio>(
    State(p): State<Private<R>>,
    headers: HeaderMap,
    Args(body): Args<Prepare>,
) -> Reply {
    authorized(&headers, &p.token)?;
    let before = StaticDrawing::new(body.brightness, &body.before)
        .map_err(|e| ApiError(StatusCode::BAD_REQUEST, e.into()))?;
    let after = StaticDrawing::new(body.brightness, &body.after)
        .map_err(|e| ApiError(StatusCode::BAD_REQUEST, e.into()))?;
    reply(
        p.controller
            .timed_prepare(body.id, body.deadline_ms, before, after)
            .await,
    )
}
async fn reveal<R: Radio>(
    State(p): State<Private<R>>,
    headers: HeaderMap,
    Args(body): Args<Ticket>,
) -> Reply {
    authorized(&headers, &p.token)?;
    reply(p.controller.timed_reveal(body.id).await)
}
async fn abort_timed<R: Radio>(
    State(p): State<Private<R>>,
    headers: HeaderMap,
    Args(body): Args<Ticket>,
) -> Reply {
    authorized(&headers, &p.token)?;
    Ok(axum::Json(
        json!({"ok":{"outcome":p.controller.timed_abort(body.id)?}}),
    ))
}
#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;

    #[test]
    fn private_probe_has_no_browser_arguments_or_default_capability() {
        assert!(empty_object(&json!({})).is_ok());
        assert!(empty_object(&json!([])).is_err());
        assert!(empty_object(&Value::Null).is_err());
        assert!(empty_object(&json!({"pixels":[]})).is_err());
        assert!(serde_json::from_value::<Pattern>(json!({"groups":6,"pixels":[]})).is_err());
        assert!(serde_json::from_value::<Ticket>(json!({"id":1,"rgb":"ffffff"})).is_err());
        assert!(serde_json::from_value::<NativeReturn>(json!({"style":1,"rgb":"ffffff"})).is_err());
        assert!(serde_json::from_value::<NativeReturn>(json!({"style":true})).is_err());
        assert!(serde_json::from_value::<NativeReturn>(json!({"style":7})).is_ok());
        assert!(serde_json::from_value::<AccentAudition>(json!({"dark":0,"hold_ms":1250})).is_ok());
        assert!(serde_json::from_value::<AccentAudition>(json!({"dark":0,"hold_ms":1250,"rgb":"ffffff"})).is_err());
        assert!(serde_json::from_value::<AccentAudition>(json!({"dark":true,"hold_ms":1250})).is_err());
        let token = "1".repeat(64);
        let mut headers = HeaderMap::new();
        assert!(valid_token(&token));
        assert!(!valid_token(""));
        assert!(authorized(&headers, &token).is_err());
        headers.insert(TOKEN_HEADER, HeaderValue::from_static("1"));
        assert!(authorized(&headers, &token).is_err());
        headers.insert(TOKEN_HEADER, HeaderValue::from_str(&token).unwrap());
        assert!(authorized(&headers, &token).is_ok());
    }
}
