# 話そう (hanasou): Japanese speaking practice

Two tracks on the home screen:

- **Grammar**: spoken practice for every lesson of the [Yokubi](https://yoku.bi) grammar guide.
- **Situations**: voice role-play for beginner situations (konbini, café, …).

## Grammar track

Each lesson follows Yokubi's order (casual Japanese first, polite from lesson 17) and goes from
understanding to free speaking:

0. **Read**: what to notice, plus a link to the lesson on yoku.bi.
1. **Listen & understand**: hear a sentence and answer a meaning question that hinges on the grammar point.
2. **Hear the difference**: minimal pairs (e.g. だ / じゃない) and you pick the one you heard.
3. **Respond**: the partner says something, an English cue says what to answer, you say it. Answers
   are judged by meaning, so natural alternatives count. A few items from earlier lessons are mixed
   in, with ones you missed coming first.
4. **Converse**: a short free conversation that creates chances to use the grammar, with coach tips.

Practice content is generated from the guide's text by `server/content/generate_lessons.py`. It
drafts each lesson with an LLM and then has it reviewed by a second "native teacher" pass. The
result is in `server/lessons/*.json`, where the `_review` key records what the review fixed. To regenerate:

```bash
git clone https://github.com/Morgawr/yokubi /tmp/yokubi
cd server && uv run python content/generate_lessons.py --src /tmp/yokubi [--only 3,17] [--force]
```

Grammar content is adapted from **Yokubi** (https://yoku.bi), licensed **CC BY 4.0**.

## Situations track

Each scenario has three stages:

1. **Script**: the whole dialogue is on screen (furigana + English). The partner says their lines;
   you read yours. Each line is scored by comparing kana readings, with missed parts highlighted.
2. **Subtitles**: no script. An LLM plays the partner, staying close to the script; you see their
   lines with furigana and an English translation.
3. **Real talk**: nothing on screen, and the partner varies the details. Afterwards you get the
   transcript and can ask for teacher-style feedback.

Hold **Space** (or the mic button) while you speak. Pauses don't end your turn. **R** replays the
partner's last line.

## Stack

- **Pipecat** (Python) voice pipeline over a WebSocket (`FastAPIWebsocketTransport`, protobuf frames), so it works
  through any HTTPS reverse proxy
- **ElevenLabs** Scribe for STT (segmented: one upload per hold-to-talk turn), v4 Turbo for TTS (voice and model can be switched in-app; lines are cached on disk in `server/.tts-cache`)
- **DeepSeek**, or any OpenAI-compatible API, for the role-play partner, translations and feedback
- Vite + TypeScript client (`@pipecat-ai/client-js` + `@pipecat-ai/websocket-transport`)

```
transport.in → PushToTalk → ElevenLabs STT → Conductor → LLM → ReplyTap → ElevenLabs TTS → transport.out
```

- `PushToTalk` turns the client's key press/release into VAD start/stop frames, so the segmented STT
  transcribes exactly what you said while holding the key. There's no VAD model, so hesitating never cuts you off.
- `Conductor` runs the lesson: in stage 1 it speaks scripted lines (no LLM) and scores yours; in
  stages 2–3 it builds the LLM context.
- `ReplyTap` sends each LLM reply to the client with furigana (pykakasi) and an async translation.

## Run

```bash
cp .env.example .env          # add your keys

cd web && npm install && npm run build && cd ..
cd server && uv sync && uv run python main.py
# open http://127.0.0.1:7860
```

For UI development, also run `npm run dev` in `web/` and open http://localhost:5173 (it proxies `/api` to :7860).

Offline pipeline test (no API keys needed): `cd server && uv run python tests/test_pipeline.py`

## Accounts and deployment

With `OIDC_*` and `SESSION_SECRET` set (see `.env.example`), every page and API call needs a login
through the OpenID Connect provider, and lesson progress and settings are saved per account
(SQLite in `DATA_DIR`). Without them the app runs single-user, with no login.

The `Dockerfile` builds one image (web client + server, port 8000). Mount a volume at `/data`
for saved progress and the TTS cache. GitHub Actions publishes `ghcr.io/kanareklife/hanasou:edge`
on every push to `main`.

## Adding scenarios

Edit `server/scenarios.json`. Mark furigana with `{漢字|かんじ}`. `{{name}}` and `{{country}}` are
filled from the settings on the home screen. Lines alternate between `partner` and `you`, and either side can start.

## License

Code: [MIT](LICENSE). Grammar-lesson content in `server/lessons/`: adapted from
[Yokubi](https://yoku.bi), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
