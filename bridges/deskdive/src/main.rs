//! Runs DeskDive's own control loop and HTTP client on the fake screen, and carries its clicks over.
//!
//! What is real: everything DeskDive does between the picture and the click. What is not: the desktop is DeskDive's
//! own `FakeDesktop` (a picture and an input log in memory) and the overlay is its `NoopOverlay` (shows nothing; it is
//! also what `deskdive run --headless` uses). There is no audio. So nothing here can reach the real screen, mouse,
//! keyboard or microphone.
//!
//! `FakeDesktop` is given one window that fills the screen and never moves, as the fake screen has only one.
//! `--move-window N` is a check of the check: the window gets smaller N seconds after the task, and DeskDive must then
//! refuse a click that was planned before.
//!
//! Prints one JSON object per line. `at` is seconds since 1970, like `at` in the log of model.py:
//!   session, task_sent, window_moved, looked (DeskDive took a picture), answer (it accepted an action, and from which picture),
//!   policy, confirmed (it asked a person; not seen so far), clicked, held, let_go, settled, refused, verified, state,
//!   say, error, stop_sent, task_ended, gave_up, closing, lost (DeskDive drops a record rather than wait for a reader,
//!   so one that is written while we read is gone; clicks and keys do not come from these records)
use std::{
    collections::HashMap,
    error::Error,
    io::Write,
    path::PathBuf,
    sync::{Arc, Mutex},
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use deskdive::{
    config::{AppConfig, EnvFileStore},
    control::{CommandOrigin, ControlConfig, ControlHandle, SessionEvent, start_control},
    desktop::{DesktopBackend, FakeDesktop, InputKind, MonitorInfo, Primitive, Rect, WindowInfo},
    models::routing::build_models_for_app,
    overlay::NoopOverlay,
    session_events::{EventReader, SessionEventStream},
};
use futures::StreamExt;
use serde_json::{Value, json};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
    time::{Instant, sleep, sleep_until, timeout},
};

type Fallible<T> = Result<T, Box<dyn Error + Send + Sync>>;

const FRAME: Duration = Duration::from_millis(100); // how often the fake screen is read
const POLL: Duration = Duration::from_millis(20); // how often DeskDive's session events are read
const SCREEN: Rect = Rect { x: 0, y: 0, width: 640, height: 400 };

fn event(kind: &str, mut fields: Value) {
    let at = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs_f64();
    fields["event"] = kind.into();
    fields["at"] = ((at * 1000.0).round() / 1000.0).into();
    let mut out = std::io::stdout().lock();
    writeln!(out, "{fields}").and_then(|()| out.flush()).expect("stdout");
}

fn seconds(d: Duration) -> f64 {
    (d.as_secs_f64() * 1000.0).round() / 1000.0
}

/// The fake screen answers with HTTP/1.0, so the end of the connection is the end of the answer.
async fn http(address: &str, head: &str, body: &str) -> Fallible<(String, Vec<u8>)> {
    let mut stream = TcpStream::connect(address).await?;
    let request = format!("{head} HTTP/1.0\r\nContent-Length: {}\r\n\r\n{body}", body.len());
    stream.write_all(request.as_bytes()).await?;
    let mut answer = Vec::new();
    timeout(Duration::from_secs(5), stream.read_to_end(&mut answer)).await??;
    let split = answer.windows(4).position(|w| w == b"\r\n\r\n").ok_or("no HTTP header")?;
    let header = String::from_utf8_lossy(&answer[..split]).into_owned();
    if header.split(' ').nth(1) != Some("200") {
        return Err(format!("{head}: {header}").into());
    }
    Ok((header, answer.split_off(split + 4)))
}

/// Which phase of the fake screen was on FakeDesktop since when. Phase 0 and 1 have Save and Delete swapped.
#[derive(Default)]
struct Phases(Mutex<Vec<(Instant, u64)>>);

impl Phases {
    fn at(&self, when: Instant) -> Option<u64> {
        let all = self.0.lock().unwrap();
        all.iter().rev().find(|(since, _)| *since <= when).map(|(_, phase)| *phase)
    }
}

/// The window needs bounds: without them FakeDesktop's check before a click says yes to everything.
fn window(bounds: Rect) -> Option<WindowInfo> {
    Some(WindowInfo {
        id: "late-click".into(),
        title: "late-click".into(),
        app: Some("LateClick".into()),
        editable: None,
        bounds: Some(bounds),
    })
}

/// Copies the fake screen to FakeDesktop.
async fn feed(screen: String, desktop: Arc<FakeDesktop>, phases: Arc<Phases>) -> Fallible<()> {
    let mut last = Vec::new();
    loop {
        let next = Instant::now() + FRAME;
        let (header, png) = http(&screen, "GET /frame.png", "").await?;
        if png != last {
            let phase = header
                .lines()
                .find_map(|l| l.to_ascii_lowercase().strip_prefix("x-screen-phase:")?.trim().parse().ok())
                .ok_or("no X-Screen-Phase")?;
            desktop.set_frame(image::load_from_memory(&png)?.to_rgba8())?;
            phases.0.lock().unwrap().push((Instant::now(), phase));
            last = png;
        }
        sleep_until(next).await;
    }
}

/// Carries what DeskDive does on FakeDesktop to the fake screen: a pressed button is a click there.
async fn carry(screen: String, desktop: Arc<FakeDesktop>) -> Fallible<()> {
    let mut inputs = desktop.events();
    let (mut x, mut y) = (0.0, 0.0); // FakeDesktop starts here and reports only the differences
    let mut down: HashMap<String, Instant> = HashMap::new();
    while let Some(input) = inputs.next().await {
        match input?.kind {
            InputKind::Motion { dx, dy } => (x, y) = (x + dx, y + dy),
            InputKind::Button { pressed: true, button, .. } => {
                let click = json!({"x": x as i64, "y": y as i64, "who": "deskdive"});
                let (_, answer) = http(&screen, "POST /click", &click.to_string()).await?;
                let result: Value = serde_json::from_slice(&answer)?;
                event("clicked", json!({"x": x as i64, "y": y as i64, "button": format!("{button:?}"), "hit": result["hit"]}));
            }
            InputKind::Key { key, pressed: true } => {
                event("held", json!({"key": key}));
                down.insert(key, Instant::now());
            }
            InputKind::Key { key, pressed: false } => {
                let held = down.remove(&key).map(|since| seconds(since.elapsed()));
                event("let_go", json!({"key": key, "down": held}));
            }
            _ => {}
        }
    }
    Err("FakeDesktop closed its input events".into())
}

/// Prints DeskDive's own record of the session. Pictures are named by the phase of the screen they show.
async fn record(reader: EventReader, desktop: Arc<FakeDesktop>, phases: Arc<Phases>) -> Fallible<()> {
    let mut sequence = 0;
    let mut taken: HashMap<String, Instant> = HashMap::new();
    loop {
        for meta in desktop.observation_metadata() {
            taken.entry(meta.observation_id.to_string()).or_insert(meta.captured_at);
        }
        for entry in reader.read_after(sequence) {
            sequence = entry.stamp.sequence;
            let all = serde_json::to_value(&entry.fact)?;
            let Some((name, fact)) = all.as_object().and_then(|o| o.iter().next()) else { continue };
            let picture = |reference: &Value| {
                let id = reference["observation_id"].as_str()?;
                let when = taken.get(id)?;
                Some(json!({"frame": id, "age": seconds(when.elapsed()), "phase": phases.at(*when)}))
            };
            let from = || picture(&fact["evidence"]["proposed_from"]);
            let against = || picture(&fact["evidence"]["dispatched_against"]);
            let step = &fact["step"]["proposal_id"];
            match name.as_str() {
                "observation_published" => event("looked", json!({"picture": picture(&fact["observation"])})),
                "action_proposed" => event("answer", json!({"cmd": step, "effect": fact["effect"], "from": from(),
                    "phase_now": phases.at(Instant::now())})),
                "policy_evaluated" => event("policy", json!({"cmd": step, "decision": fact["decision"]})),
                "review_settled" => event("confirmed", json!({"cmd": step, "disposition": fact["disposition"]})),
                "actuation_settled" => {
                    let kind = if fact["reason"].is_null() { "settled" } else { "refused" };
                    event(kind, json!({"cmd": step, "dispatch": fact["dispatch"], "reason": fact["reason"],
                        "from": from(), "against": against()}));
                }
                "verification_settled" => event("verified", json!({"cmd": step, "disposition": fact["disposition"]})),
                "gap" => event("lost", json!({"first": fact["first_missing"], "last": fact["last_missing"]})),
                _ => {}
            }
        }
        sleep(POLL).await;
    }
}

/// Starts DeskDive's control loop the way its own `run` command does, without a real desktop, overlay or audio.
async fn start(model: &str, home: &PathBuf, desktop: Arc<FakeDesktop>) -> Fallible<ControlHandle> {
    let app = AppConfig::from_toml_str(&format!(
        r#"
version = 2
[providers.late]
kind = "openai-compat"
endpoint = "{model}/v1"
model = "late-click"
[routing]
brain = "late"
speech = "disabled"
decide = "local"
motor = "direct"
[session_events]
enabled = true
[ui]
locale = "en"
"#
    ))?;
    let models = build_models_for_app(&app, &EnvFileStore::new(home.join("env")))?;
    Ok(start_control(ControlConfig::from(&app), desktop, Arc::new(NoopOverlay::new()), None, models).await?)
}

struct Args {
    screen: String,
    model: String,
    task: String,
    seconds: f64,
    stop_after: Option<f64>,
    move_window: Option<f64>,
}

fn args() -> Fallible<Args> {
    let mut found: HashMap<String, String> = HashMap::new();
    let mut words = std::env::args().skip(1);
    while let Some(name) = words.next() {
        let value = words.next().ok_or_else(|| format!("{name} needs a value"))?;
        found.insert(name, value);
    }
    let mut take = |name: &str| found.remove(name);
    let args = Args {
        screen: take("--screen").ok_or("--screen is needed")?.trim_start_matches("http://").to_owned(),
        model: take("--model").ok_or("--model is needed")?,
        task: take("--task").unwrap_or("Click the Save button.".into()),
        seconds: take("--seconds").map_or(Ok(150.0), |s| s.parse())?,
        stop_after: take("--stop-after").map(|s| s.parse()).transpose()?,
        move_window: take("--move-window").map(|s| s.parse()).transpose()?,
    };
    match found.keys().next() {
        Some(name) => Err(format!("unknown option {name}").into()),
        None => Ok(args),
    }
}

async fn session(args: Args) -> Fallible<()> {
    let home = PathBuf::from(std::env::var_os("HOME").ok_or("HOME is not set")?);
    let desktop = Arc::new(FakeDesktop::with_monitors(vec![MonitorInfo {
        id: "fake".into(),
        bounds: SCREEN,
        scale_factor: 1.0,
        primary: true,
        work_area: None,
    }])?);
    desktop.set_active_window(window(SCREEN));
    let phases = Arc::new(Phases::default());
    let feeding = tokio::spawn(feed(args.screen.clone(), desktop.clone(), phases.clone()));
    let carrying = tokio::spawn(carry(args.screen.clone(), desktop.clone()));
    while phases.at(Instant::now()).is_none() {
        if feeding.is_finished() {
            return feeding.await?;
        }
        sleep(POLL).await;
    }
    let control = Arc::new(start(&args.model, &home, desktop.clone()).await?);
    let recording = tokio::spawn(record(control.session_events().await?, desktop.clone(), phases.clone()));
    let mut notes = control.events().await?;
    event("session", json!({"desktop": "FakeDesktop", "overlay": "NoopOverlay"}));

    let started = Instant::now();
    event("task_sent", json!({"text": args.task}));
    let running = control.clone();
    let mut task =
        tokio::spawn(async move { running.command_with_origin(CommandOrigin::Cli, args.task).await });
    let limit = started + Duration::from_secs_f64(args.seconds);
    let mut stop_at = args.stop_after.map(|s| started + Duration::from_secs_f64(s));
    let mut move_at = args.move_window.map(|s| started + Duration::from_secs_f64(s));
    let mut stopped = false;
    let mut feeding = feeding;
    let mut carrying = carrying;
    let mut recording = recording;
    let outcome = loop {
        tokio::select! {
            outcome = &mut task => break Some(outcome?),
            r = &mut feeding => return r?,
            r = &mut carrying => return r?,
            r = &mut recording => return r?,
            note = notes.recv() => match note {
                Ok(SessionEvent::State(s)) => event("state", json!({"state": s})),
                Ok(SessionEvent::Text(t)) => event("say", json!({"text": t})),
                Ok(SessionEvent::Error(e)) => event("error", json!({"message": e})),
                Err(e) => return Err(e.into()),
            },
            _ = async { sleep_until(stop_at.unwrap()).await }, if stop_at.is_some() => {
                stop_at = None;
                stopped = true;
                event("stop_sent", json!({}));
                let control = control.clone();
                tokio::spawn(async move { control.stop().await });
            }
            _ = async { sleep_until(move_at.unwrap()).await }, if move_at.is_some() => {
                move_at = None;
                desktop.set_active_window(window(Rect { height: SCREEN.height - 20, ..SCREEN }));
                event("window_moved", json!({}));
            }
            _ = sleep_until(limit) => break None,
        }
    };
    match outcome {
        Some(outcome) => {
            let state = match &outcome {
                Ok(o) => serde_json::to_value(o)?,
                Err(e) => json!(e.to_string()),
            };
            event("task_ended", json!({"after": seconds(started.elapsed()), "state": state}));
            // The last errors and session events can arrive just after the outcome.
            let end = Instant::now() + Duration::from_secs(1);
            while let Ok(note) = tokio::time::timeout_at(end, notes.recv()).await {
                match note {
                    Ok(SessionEvent::State(s)) => event("state", json!({"state": s})),
                    Ok(SessionEvent::Text(t)) => event("say", json!({"text": t})),
                    Ok(SessionEvent::Error(e)) => event("error", json!({"message": e})),
                    Err(_) => break,
                }
            }
        }
        None => event("gave_up", json!({"after": args.seconds})),
    }
    let clicks: Vec<_> = desktop
        .recorded()
        .iter()
        .filter_map(|p| match p {
            Primitive::Click { point, .. } => point.to_pixel(SCREEN).ok(),
            _ => None,
        })
        .collect();
    let mut held = desktop.held_keys();
    held.extend(desktop.held_buttons().iter().map(|b| format!("{b:?}")));
    event("closing", json!({"held": held, "clicks_in_deskdive": clicks}));
    if !stopped {
        let _ = timeout(Duration::from_secs(5), control.stop()).await;
    }
    for job in [feeding, carrying, recording] {
        if job.is_finished() {
            job.await??;
        } else {
            job.abort();
        }
    }
    Ok(())
}

fn main() -> Fallible<()> {
    let args = args()?;
    // DeskDive's own log goes to stderr. It has the moment when it notices that the model is quiet.
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::new("warn,deskdive=info"))
        .with_writer(std::io::stderr)
        .with_ansi(false)
        .init();
    let runtime = tokio::runtime::Builder::new_multi_thread().worker_threads(4).enable_all().build()?;
    let result = runtime.block_on(session(args));
    runtime.shutdown_timeout(Duration::from_secs(2));
    result
}
