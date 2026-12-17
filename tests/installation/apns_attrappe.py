"""APNs-Attrappe für den Ende-zu-Ende-Test der Installation (Ablauf I13, tests/installation/los.sh): nimmt wie Apple
`POST /3/device/<token>` an (HTTP/1.1, ohne TLS; die Zentrale hat dafür APNS_URL) und antwortet immer 200. Sie merkt
sich jede Anfrage (Pfad, die APNs-Kopfzeilen, Körper als Text) und gibt sie unter `GET /empfangen` als JSON-Liste aus.
Läuft im Image des Relays (aiohttp), Port 8443.
"""
from aiohttp import web

KOPF = ("apns-push-type", "apns-topic", "apns-priority", "apns-expiration", "apns-collapse-id")
empfangen = []


async def push(request: web.Request) -> web.Response:
    roh = await request.read()
    empfangen.append({
        "pfad": request.path,
        "token": request.match_info["token"],
        "kopf": {k: request.headers.get(k, "") for k in KOPF},
        "jwt": request.headers.get("authorization", "").lower().startswith("bearer "),
        "koerper": roh.decode("utf-8", "replace"),
    })
    return web.Response(status=200, headers={"apns-id": f"attrappe-{len(empfangen)}"})


async def liste(_: web.Request) -> web.Response:
    return web.json_response(empfangen)


app = web.Application()
app.router.add_post("/3/device/{token}", push)
app.router.add_get("/empfangen", liste)

if __name__ == "__main__":
    web.run_app(app, host="0.0.0.0", port=8443, print=None)
