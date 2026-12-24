"""Prepare one reusable interview portrait sheet. Never send interview data or audio."""
from pathlib import Path
from time import sleep

import httpx

from config import settings

OUTPUT = Path(__file__).resolve().parents[1] / "frontend" / "interviewer.png"
ENDPOINT = "https://api.elevenlabs.io/v1/flows/image"
PROMPT = (
    "Square 2x2 animation sprite sheet, exactly four identical equal square tiles, "
    "no margins, no gutters, no lines, no lettering. Polished 3D editorial illustration "
    "of a fictional adult female HR interviewer, dark bob haircut, navy blazer, warm "
    "neutral expression, soft teal studio background. Front facing head and shoulders, "
    "centered inside each tile. Repeat the exact same pose, position, lighting, hair "
    "and face in each tile. Only lips change. Top left lips closed, top right lips "
    "slightly parted, bottom left mouth half open speaking, bottom right speaking ah."
)


def generate(client, key):
    headers = {"xi-api-key": key}
    response = client.post(ENDPOINT, headers=headers, json={
        "model_id": "gemini-3-pro-image", "prompt": PROMPT,
        "aspect_ratio": "1:1", "resolution": "1K",
    })
    job = response.raise_for_status().json()
    for _ in range(90):
        if job["status"] == "completed":
            # The signed download goes to storage without the ElevenLabs API key.
            url = httpx.URL(job["content_url"])
            if url.scheme != "https":
                raise ValueError("Geçersiz indirme adresi.")
            data = client.get(url).raise_for_status().content
            if not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
                raise ValueError("PNG bekleniyordu.")
            size = int.from_bytes(data[16:20], "big")
            if size < 512 or size % 2 or data[16:20] != data[20:24]:
                raise ValueError("Kare görsel bekleniyordu.")
            return data
        if job["status"] == "failed":
            raise ValueError("Görsel üretilemedi.")
        sleep(2)
        job = client.get(f"{ENDPOINT}/{job['id']}", headers=headers).raise_for_status().json()
    raise ValueError("Görsel zamanında hazır olmadı.")


def main():
    if not settings.has_elevenlabs_key:
        raise SystemExit(".env dosyasında ELEVENLABS_API_KEY gerekli.")
    if OUTPUT.exists():
        raise SystemExit("Görsel zaten hazır. Yenilemek için frontend/interviewer.png dosyasını başka yere taşıyın.")
    try:
        with httpx.Client(timeout=30) as client:
            data = generate(client, settings.ELEVENLABS_API_KEY)
        with OUTPUT.open("xb") as file:
            file.write(data)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        raise SystemExit(f"HTTP {code}. Pro planını ve Image & Video veya Flows iznini kontrol edin.") from None
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        raise SystemExit("Görsel kaydedilemedi. Tekrar denemeden önce ElevenLabs üretim geçmişini kontrol edin.") from None
    print("Görsel hazır. Sayfayı yenileyip Doğal mülakatı seçin.")


if __name__ == "__main__":
    main()
