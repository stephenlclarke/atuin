//! Verify the public account clients against an isolated HTTP service.
#![cfg(all(feature = "sync", feature = "hub"))]

use std::time::Duration;

use atuin_client::auth::{
    AuthClient, AuthResponse, HubAuthClient, LegacyAuthClient, MutateResponse,
};
use atuin_client::hub::{self, HubAuthSession, HubAuthStatus};
use atuin_client::settings::{DbLocation, Settings};
use rstest::rstest;
use secrecy::{ExposeSecret, SecretString};
use serde_json::json;
use wiremock::matchers::{body_partial_json, header, method, path, query_param};
use wiremock::{Mock, MockServer, ResponseTemplate};

const TOKEN: &str = "atapi_fixture";
const TIMEOUT: Duration = Duration::from_secs(10);

#[rstest]
#[case::login(false, 200, "success")]
#[case::register(true, 201, "success")]
#[case::challenge(false, 403, "2fa_required")]
#[case::denied(false, 403, "locked")]
#[case::credentials(false, 401, "invalid credentials")]
#[case::duplicate(true, 409, "taken")]
#[case::invalid_login_response(false, 503, "503")]
#[case::invalid_registration_response(true, 503, "503")]
#[tokio::test]
async fn sign_in(#[case] register: bool, #[case] status: u16, #[case] expected: &str) {
    let server = MockServer::start().await;
    let response = ResponseTemplate::new(status);
    let response = match status {
        200 | 201 => {
            response.set_body_json(json!({"session":TOKEN,"auth":"hub","user_id":"user-1"}))
        }
        503 => response.set_body_string("unavailable"),
        _ => response.set_body_json(json!({"reason":expected,"code":expected})),
    };
    let endpoint = if register {
        "register"
    } else {
        "login"
    };
    Mock::given(method("POST"))
        .and(path(format!("/tenant/api/v0/{endpoint}")))
        .and(body_partial_json(json!({"username":"tester"})))
        .respond_with(response)
        .expect(1)
        .mount(&server)
        .await;
    let client = HubAuthClient::new(&format!("{}/tenant", server.uri()).parse().unwrap(), None);
    let secret = SecretString::from("local fixture");
    let result = if register {
        client.register("tester", "example@example.invalid", &secret).await
    } else {
        client.login("tester", &secret, None).await
    };
    match result {
        Ok(AuthResponse::Success {
            session,
            auth_type,
            user_id,
        }) => {
            assert_eq!(expected, "success");
            assert_eq!(session.expose_secret(), TOKEN);
            assert_eq!(auth_type.as_deref(), Some("hub"));
            assert_eq!(user_id.as_deref(), Some("user-1"));
        }
        Ok(AuthResponse::TwoFactorRequired) => assert_eq!(expected, "2fa_required"),
        Err(e) => {
            assert!(status >= 400 && expected != "2fa_required");
            assert!(e.to_string().contains(expected), "{e}");
        }
    }
}

#[rstest]
#[case::challenge(403, "2fa_required", "challenge")]
#[case::invalid(403, "invalid_2fa_code", "invalid two-factor code")]
#[case::denied(403, "denied", "reason from server")]
#[case::ok(204, "", "ok")]
#[case::unauthorized(401, "", "password is incorrect")]
#[case::forbidden(403, "", "invalid login details")]
#[case::server_error(500, "", "500")]
#[tokio::test]
async fn change_hub_account(
    #[case] status: u16,
    #[case] code: &str,
    #[case] expected: &str,
    #[values(false, true)] delete: bool,
) {
    let server = MockServer::start().await;
    let response = ResponseTemplate::new(status);
    let response = if code.is_empty() {
        response
    } else {
        response.set_body_json(json!({"reason":"reason from server","code":code}))
    };
    let (verb, endpoint) = if delete {
        ("DELETE", "account")
    } else {
        ("PATCH", "account/password")
    };
    Mock::given(method(verb))
        .and(path(format!("/api/v0/{endpoint}")))
        .and(header("authorization", format!("Bearer {TOKEN}")))
        .and(body_partial_json(json!({"totp_code":"123456"})))
        .respond_with(response)
        .expect(1)
        .mount(&server)
        .await;
    let client = HubAuthClient::new(&server.uri().parse().unwrap(), Some(TOKEN.into()));
    let secret = "old".into();
    let otp = "123456".into();
    let result = if delete {
        client.delete_account(&secret, Some(&otp)).await
    } else {
        client.change_password(&secret, &"new".into(), Some(&otp)).await
    };
    match result {
        Ok(MutateResponse::Success) => assert_eq!(expected, "ok"),
        Ok(MutateResponse::TwoFactorRequired) => assert_eq!(expected, "challenge"),
        Err(e) => assert!(e.to_string().contains(expected), "{e}"),
    }
}

#[rstest]
#[tokio::test]
async fn missing_or_legacy_tokens_stay_local(#[values(None, Some("legacy"))] token: Option<&str>) {
    let server = MockServer::start().await;
    let client = HubAuthClient::new(&server.uri().parse().unwrap(), token.map(Into::into));
    let old = "old".into();
    for result in [
        client.delete_account(&old, None).await,
        client.change_password(&old, &"new".into(), None).await,
    ] {
        assert!(result.err().unwrap().to_string().contains("atuin login"));
    }
    assert!(server.received_requests().await.unwrap().is_empty());
}

#[rstest]
#[case(200, "")]
#[case(401, "password is incorrect")]
#[case(403, "invalid login details")]
#[case(500, "unknown error")]
#[tokio::test]
async fn legacy_account_changes(#[case] status: u16, #[case] expected: &str) {
    let server = MockServer::start().await;
    for (verb, endpoint) in [("PATCH", "/account/password"), ("DELETE", "/account")] {
        Mock::given(method(verb))
            .and(path(endpoint))
            .and(header("authorization", "Token legacy"))
            .respond_with(ResponseTemplate::new(status))
            .expect(1)
            .mount(&server)
            .await;
    }
    let client = LegacyAuthClient::new(
        &server.uri().parse().unwrap(),
        Some("legacy".into()),
        TIMEOUT,
        TIMEOUT,
        Default::default(),
    );
    let old = "old".into();
    for result in [
        client.change_password(&old, &"new".into(), None).await,
        client.delete_account(&old, None).await,
    ] {
        match result {
            Ok(MutateResponse::Success) => assert_eq!(status, 200),
            Err(e) => assert!(status != 200 && e.to_string().contains(expected), "{e}"),
            _ => panic!("legacy sync does not request a second factor"),
        }
    }
}

#[rstest]
#[tokio::test]
async fn browser_login(#[values(false, true)] denied: bool) {
    let server = MockServer::start().await;
    let code = "a b+c&d";
    Mock::given(method("POST"))
        .and(path("/auth/cli/code"))
        .respond_with(ResponseTemplate::new(200).set_body_json(json!({"code":code})))
        .expect(1)
        .mount(&server)
        .await;
    let session = HubAuthSession::start(&server.uri().parse().unwrap()).await.unwrap();
    assert_eq!(session.auth_url.path(), "/auth/cli");
    assert_eq!(session.auth_url.query_pairs().next().unwrap().1, code);
    let verify =
        || Mock::given(method("POST")).and(path("/auth/cli/verify")).and(query_param("code", code));
    for status in [401, 503, 200] {
        let _response = verify()
            .respond_with(ResponseTemplate::new(status).set_body_json(json!({})))
            .expect(1)
            .mount_as_scoped(&server)
            .await;
        assert!(matches!(session.poll().await.unwrap(), HubAuthStatus::Pending));
    }
    let reply = if denied {
        json!({"error":"cancelled"})
    } else {
        json!({"token":TOKEN,"user_id":"a"})
    };
    verify()
        .respond_with(ResponseTemplate::new(200).set_body_json(reply))
        .expect(1)
        .mount(&server)
        .await;
    let result = session.wait_for_completion(TIMEOUT, Duration::from_millis(20), "Waiting").await;
    if denied {
        assert!(result.unwrap_err().to_string().contains("cancelled"));
    } else {
        let new = result.unwrap();
        assert_eq!(new.token.expose_secret(), TOKEN);
        assert_eq!(new.user_id.as_deref(), Some("a"));
    }
}

#[rstest]
#[tokio::test]
async fn link_and_remove_session() {
    let dir = tempfile::tempdir().unwrap();
    let mut settings = Settings::utc();
    settings.data_dir = dir.path().to_owned().try_into().unwrap();
    settings.meta.db_path = DbLocation::File(dir.path().join("meta.db").try_into().unwrap());
    let server = MockServer::start().await;
    let url = server.uri().parse().unwrap();
    let legacy = "legacy".into();
    assert!(hub::link_account(&url, &legacy, &settings).await.is_err());
    hub::save_session(
        &hub::NewHubSession {
            token: TOKEN.into(),
            user_id: None,
        },
        &settings,
    )
    .await
    .unwrap();
    for status in [200, 409, 403] {
        let _response = Mock::given(method("POST"))
            .and(path("/api/v0/account/link"))
            .and(header("authorization", format!("Bearer {TOKEN}")))
            .and(body_partial_json(json!({"token":"legacy"})))
            .respond_with(ResponseTemplate::new(status))
            .expect(1)
            .mount_as_scoped(&server)
            .await;
        assert_eq!(hub::link_account(&url, &legacy, &settings).await.is_ok(), status != 403);
    }
    hub::delete_session(&settings).await.unwrap();
    assert!(hub::get_session_token(&settings).await.unwrap().is_none());
}
