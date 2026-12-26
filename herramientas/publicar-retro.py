"""Publicador de contenido previamente aprobado. No toma URLs ni licencias del cliente."""
import base64, hashlib, json, os, re, subprocess, sys, tempfile
from pathlib import Path
from urllib.parse import urlsplit
ROOT = Path(__file__).resolve().parent.parent
REPO = "NexumID/retro-juegos"
def gh(*args, input=None):
    return subprocess.run(["gh", *args], input=input, text=True, capture_output=True, check=True).stdout
def approved():
    document = json.loads((ROOT / "retro-autorizados.json").read_text())
    result = {}
    for asset in document["assets"]:
        if (not re.fullmatch(r"[a-z0-9-]{1,64}", asset["id"]) or asset["id"] in result
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", asset["filename"])
            or not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"])
            or asset["system"] not in {"snes", "arcade", "neogeo", "bios"}
            or not 0 < asset["size"] <= 64 * 1024 * 1024
            or not asset["license"].strip()):
            raise ValueError("Registro de autorizacion invalido")
        url = urlsplit(asset["source"])
        if url.scheme != "https" or url.netloc not in {"raw.githubusercontent.com", "github.com"} or not url.path.startswith("/NexumID/") or url.query or url.fragment:
            raise ValueError("Origen no aprobado")
        result[asset["id"]] = asset
    return result
def download(a, folder):
    p = folder / a["filename"]
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https", "--proto-redir", "=https", "--max-filesize", str(a["size"]), "--max-time", "120", "--output", str(p), a["source"]], check=True)
    if p.stat().st_size != a["size"] or hashlib.sha256(p.read_bytes()).hexdigest() != a["sha256"]:
        raise ValueError("Archivo no coincide con el origen aprobado")
    return p
def load_catalog():
    f = json.loads(gh("api", "repos/"+REPO+"/contents/catalogo.json?ref=main"))
    c = json.loads(base64.b64decode(f["content"]))
    if not isinstance(c.get("games"), list):
        raise ValueError("Catalogo invalido")
    return c, f["sha"]
def duplicate(a, c):
    if a["system"] == "bios":
        return c.get("bios", {}).get("neogeo", {}).get("sha256") == a["sha256"]
    return any(g.get("system") == a["system"] and (g.get("sha256") == a["sha256"] or g.get("name", "").casefold() == a["name"].casefold()) for g in c["games"])
def save_catalog(c, sha):
    data = {"message": "Publica archivo aprobado Smart Box Retro", "branch": "main", "sha": sha,
            "content": base64.b64encode((json.dumps(c, ensure_ascii=False, indent=2)+"\n").encode()).decode()}
    gh("api", "--method", "PUT", "repos/"+REPO+"/contents/catalogo.json", "--input", "-", input=json.dumps(data))
def publish(a):
    c, _ = load_catalog()
    if duplicate(a, c):
        print("Ya publicado:", a["id"], flush=True)
        return
    tag = "retro-aprobado-" + a["sha256"][:24]
    with tempfile.TemporaryDirectory() as folder:
        p = download(a, Path(folder))
        # Si un intento anterior terminó tras publicar el release, reutiliza el archivo
        # solo si su tamaño y contenido coinciden exactamente.
        try:
            info = json.loads(gh("release", "view", tag, "--repo", REPO, "--json", "isDraft,assets"))
        except subprocess.CalledProcessError:
            gh("release", "create", tag, "--repo", REPO, "--draft", "--target", "main", "--title", a["name"], "--notes", a["license"])
            info = {"isDraft": True, "assets": []}
        assets = info["assets"]
        if not assets:
            if not info["isDraft"]:
                raise ValueError("Release inesperado sin archivo")
            gh("release", "upload", tag, str(p), "--repo", REPO)
        elif len(assets) != 1 or assets[0]["name"] != a["filename"] or assets[0]["size"] != a["size"]:
            raise ValueError("Release no coincide con el origen autorizado")
        check = Path(folder) / "check"
        check.mkdir()
        gh("release", "download", tag, "--repo", REPO, "--pattern", a["filename"], "--dir", str(check))
        if hashlib.sha256((check / a["filename"]).read_bytes()).hexdigest() != a["sha256"]:
            raise ValueError("SHA-256 incorrecto en GitHub Releases")
        if info["isDraft"]:
            gh("release", "edit", tag, "--repo", REPO, "--draft=false", "--latest=false")
        url = "https://github.com/"+REPO+"/releases/download/"+tag+"/"+a["filename"]
        c, sha = load_catalog()
        if duplicate(a, c):
            return
        item = dict(name=a["name"], system=a["system"], rom=url, size=a["size"], sha256=a["sha256"], license=a["license"])
        if a["system"] == "bios":
            c.setdefault("bios", {})["neogeo"] = dict(url=url, size=a["size"], sha256=a["sha256"], license=a["license"])
        else:
            c["games"].append(item)
        save_catalog(c, sha)
        print("PUBLICADO Y CONFIRMADO:", a["id"], flush=True)
def main():
    assets = approved()
    if sys.argv[1:] == ["--check"]:
        with tempfile.TemporaryDirectory() as folder:
            for a in assets.values():
                download(a, Path(folder))
                print("ORIGEN VERIFICADO SHA-256:", a["id"], flush=True)
        c, _ = load_catalog()
        print("Catalogo legible, no modificado:", len(c["games"]), flush=True)
        return
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    ids = event.get("client_payload", {}).get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 20 or any(not isinstance(i,str) or i not in assets for i in ids) or len(ids) != len(set(ids)):
        raise ValueError("Solicitud rechazada: solo se aceptan registros autorizados")
    if event.get("client_payload", {}).get("validate_only") is True:
        with tempfile.TemporaryDirectory() as folder:
            for i in ids:
                download(assets[i], Path(folder))
                print("DISPATCH VERIFICADO:", i, flush=True)
        return
    for i in ids:
        publish(assets[i])
if __name__ == "__main__":
    main()
