import os
import time
from typing import Optional, List, Dict, Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from pydantic import BaseModel

app = FastAPI(title="ESP32 Draughts Render Hub")

HUB: Dict[str, Any] = {
    "esp_jpeg": None,
    "esp_jpeg_ts": 0.0,
    "esp_frame_seq": 0,
    "pc_updated_at": 0.0,
    "board": None,          # 8x8 ints
    "turn": 1,              # 1 = W, -1 = B
    "my_turn": 1,           # 1 = W, -1 = B
    "best_move": None,      # {"nota": "c3-d4", "path": [[5,2],[4,3]], "is_capture": False, "eval": 0.12}
    "status": "WAIT",
    "pc_events": [],        # очередь событий от кнопок ESP32 для ПК
}
_EVT_SEQ = 0


class ButtonEventIn(BaseModel):
    button: str  # "reset" | "switch_side"


class PcStateIn(BaseModel):
    board: Optional[List[List[int]]] = None
    turn: int = 1
    my_turn: int = 1
    best_move: Optional[Dict[str, Any]] = None
    status: str = "OK"


@app.get("/health")
async def health():
    return {"ok": True}


# --- Эндпоинты для ESP32-CAM ---
@app.post("/api/esp/frame")
async def esp_upload_frame(request: Request):
    body = await request.body()
    if body:
        HUB["esp_jpeg"] = body
        HUB["esp_jpeg_ts"] = time.time()
        HUB["esp_frame_seq"] += 1
    return {"ok": True, "seq": HUB["esp_frame_seq"], "bytes": len(body)}


@app.post("/api/esp/button")
async def esp_button_press(request: Request):
    global _EVT_SEQ
    data = await request.json()
    btn = str(data.get("button", "")).strip().lower()
    if btn not in ("reset", "switch_side"):
        return JSONResponse({"ok": False, "error": "unknown button"}, status_code=400)
    _EVT_SEQ += 1
    item = {"id": _EVT_SEQ, "button": btn, "ts": time.time()}
    HUB["pc_events"].append(item)
    if len(HUB["pc_events"]) > 100:
        HUB["pc_events"] = HUB["pc_events"][-100:]
    return {"ok": True, "event": item}


@app.get("/api/esp/display")
async def esp_get_display():
    age = round(time.time() - HUB["pc_updated_at"], 2) if HUB["pc_updated_at"] else None
    return JSONResponse({
        "ok": True,
        "pc_age_sec": age,
        "board": HUB["board"],
        "turn": HUB["turn"],
        "my_turn": HUB["my_turn"],
        "best_move": HUB["best_move"],
        "status": HUB["status"],
    })


# --- Эндпоинты для ПК и просмотра потока ---
@app.get("/api/esp/frame.jpg")
async def get_esp_frame_jpg():
    if not HUB["esp_jpeg"]:
        return Response(status_code=204)
    return Response(
        content=HUB["esp_jpeg"],
        media_type="image/jpeg",
        headers={"X-Frame-Seq": str(HUB["esp_frame_seq"])},
    )


def _mjpeg_gen():
    last_seq = -1
    while True:
        seq = HUB["esp_frame_seq"]
        jpeg = HUB["esp_jpeg"]
        if jpeg and seq != last_seq:
            last_seq = seq
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
            )
        time.sleep(0.05)


@app.get("/api/esp/video.mjpg")
async def get_esp_video_mjpeg():
    return StreamingResponse(
        _mjpeg_gen(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.get("/api/pc/events")
async def pc_poll_events():
    events = list(HUB["pc_events"])
    HUB["pc_events"].clear()
    return {"events": events}


@app.post("/api/pc/state")
async def pc_post_state(data: Dict[str, Any]):
    HUB["pc_updated_at"] = time.time()
    if data.get("board") is not None:
        HUB["board"] = data["board"]
    HUB["turn"] = int(data.get("turn", 1))
    HUB["my_turn"] = int(data.get("my_turn", 1))
    HUB["best_move"] = data.get("best_move")
    HUB["status"] = str(data.get("status", "OK"))
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
async def index():
    return """
<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8" />
  <title>ESP32 Draughts Render Hub</title>
  <style>
    body { font-family: sans-serif; background: #16161a; color: #eee; margin: 20px; }
    .row { display: flex; gap: 20px; flex-wrap: wrap; }
    .card { background: #222229; padding: 14px; border-radius: 10px; }
    button { padding: 9px 14px; margin-right: 8px; border: none; border-radius: 6px; background: #2563eb; color: #fff; cursor: pointer; }
    button.red { background: #dc2626; }
    img { max-width: 480px; border-radius: 8px; background: #000; }
    pre { background: #111115; padding: 10px; border-radius: 6px; max-width: 460px; overflow: auto; }
  </style>
</head>
<body>
  <h2>ESP32 Draughts Render Hub</h2>
  <div style="margin-bottom: 14px;">
    <button class="red" onclick="sendBtn('reset')">Тест кнопки: Reset</button>
    <button onclick="sendBtn('switch_side')">Тест кнопки: Смена стороны</button>
  </div>
  <div class="row">
    <div class="card">
      <h3>Поток с ESP32-CAM</h3>
      <img src="/api/esp/video.mjpg" alt="ESP32 stream" />
    </div>
    <div class="card">
      <h3>Текущее состояние от ПК</h3>
      <pre id="st">Загрузка...</pre>
    </div>
  </div>
  <script>
    async function sendBtn(button) {
      await fetch('/api/esp/button', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({button})
      });
    }
    async function poll() {
      const r = await fetch('/api/esp/display');
      const j = await r.json();
      document.getElementById('st').textContent = JSON.stringify(j, null, 2);
    }
    setInterval(poll, 500);
    poll();
  </script>
</body>
</html>
"""


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
