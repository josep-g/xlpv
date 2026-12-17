#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xlpv.py — Préstecs de la Xarxa de Lectura Pública Valenciana (xlpv.gva.es)

Consulta els préstecs d'un o més carnets, renova automàticament els que vencen
aviat (si la biblioteca ho permet) i genera un informe HTML.

Ús:
    python3 xlpv.py                     # usa config.ini d'aquesta carpeta
    python3 xlpv.py --config altre.ini  # un altre fitxer de configuració
    python3 xlpv.py --html informe.html # nom de l'informe (per defecte xlpv_report.html)
    python3 xlpv.py --debug             # guarda les pàgines a debug_dumps/ (per a errors)

Novetats:
- Intenta renovar automàticament préstecs amb 2 dies o menys si hi ha botó "Renovar ... días"
- Marca com "No renovable" els préstecs que no tenen botó de renovació
- Després de renovar, recarrega Mi biblioteca i compara venciments
- Report HTML amb columna Estat i colors:
  - verd: renovat automàticament
  - groc: renovable
  - gris: no renovable
  - roig: venç en 2 dies o menys
"""
from __future__ import annotations

import sys
import html as html_mod
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

BASE = "https://xlpv.gva.es"
HOME0 = f"{BASE}/abnopac/"
HOME1 = f"{BASE}/cginet-bin/abnetop/"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0 Safari/537.36"
)

import configparser

def _get_tz() -> ZoneInfo:
    try:
        return ZoneInfo("Europe/Madrid")
    except ZoneInfoNotFoundError:
        import tzdata  # noqa: F401
        return ZoneInfo("Europe/Madrid")

TZ = _get_tz()

def _find_config_path() -> Path:
    """Per defecte, config.ini al costat de xlpv.py."""
    return Path(__file__).resolve().parent / "config.ini"


def load_users_from_config(config_path: Optional[Path] = None) -> dict[str, str]:
    config_path = Path(config_path) if config_path else _find_config_path()
    config = configparser.ConfigParser()
    read_files = config.read(config_path, encoding="utf-8")

    if not read_files:
        raise RuntimeError(f"No s'ha trobat {config_path}. Copia config.ini.example com a config.ini i omple'l.")

    section = "xlpv_users"
    if section not in config:
        raise RuntimeError(f"Falta la secció [{section}] en config.ini")

    users: dict[str, str] = {}
    for user, pwd in config[section].items():
        user = user.strip()
        pwd = pwd.strip()
        if user and pwd:
            users[user] = pwd

    if not users:
        raise RuntimeError("No hi ha usuaris configurats en [xlpv_users]")

    return users


@dataclass
class Prestec:
    titol: str
    biblioteca: str
    venciment: datetime
    dies_restants: int
    prbarc: str = ""
    renovable: bool = False
    renovat_auto: bool = False
    estat: str = ""
    finestra_renovacio_dies: Optional[int] = None
    max_renovacions: Optional[int] = None
    renovacions_fetes: Optional[int] = None

@dataclass
class UserReport:
    user_id: str
    full_name: str
    prestecs: List[Prestec]
    suspes_fins: Optional[str] = None
    error: Optional[str] = None

META_REFRESH_RE = re.compile(
    r'<meta[^>]+http-equiv=["\']refresh["\'][^>]+content=["\'][^"\']*url=([^"\']+)["\']',
    re.I
)
TIMEOUT_VAR_URL_RE = re.compile(r"var\s+url\s*=\s*['\"]([^'\"]+)['\"]\s*;", re.I)
TIMEOUT_REPLACE_RE = re.compile(r"location\.replace\(\s*(?:url|['\"][^'\"]+['\"])\s*\)", re.I)

HCGI_SPAN_RE = re.compile(r'<span\s+id=["\']hcgi["\']>\s*([^<\s]+)\s*</span>', re.I)
ABNETOP_PATH_RE = re.compile(r"(/cginet-bin/abnetop/[^\"'\s<>]+)", re.I)

FORM_ANY_RE = re.compile(r'<form\b[^>]*>.*?</form>', re.I | re.S)
ACTION_RE = re.compile(r'action=["\']([^"\']+)["\']', re.I)
INPUT_RE = re.compile(r'<input\b[^>]*>', re.I)
NAME_RE = re.compile(r'name=["\']([^"\']+)["\']', re.I)
VALUE_RE = re.compile(r'value=["\']([^"\']*)["\']', re.I)

VARJSON_LECTOR_RE = re.compile(r'<div[^>]+id=["\']varJSONlector["\'][^>]*>.*?</div>', re.I | re.S)
LENOMB_RE = re.compile(r'<[^>]*id=["\']lenomb["\'][^>]*>(.*?)</', re.I | re.S)
LEAPEL_RE = re.compile(r'<[^>]*id=["\']leapel["\'][^>]*>(.*?)</', re.I | re.S)
LOGIN_BLOCK_RE = re.compile(r'<div[^>]+id=["\']login["\'][^>]*>(.*?)</div>', re.I | re.S)
QHD_RE = re.compile(r'<span[^>]+class="[^"]*\bq-hd--lt-md\b[^"]*"[^>]*>([^<]+)</span>', re.I | re.S)

MYLIB_HREF_RE = re.compile(r'href=["\']([^"\']*ACC=210[^"\']*)["\']', re.I)

VARJSON_ITEM_RE = re.compile(r'<p[^>]*class=["\']varJSONpr\b[^"\']*["\'][^>]*>(.*?)</p>', re.I | re.S)
SPAN_TIT_RE = re.compile(r'<span[^>]*class=["\']tititu["\'][^>]*>(.*?)</span>', re.I | re.S)
SPAN_DESC_RE = re.compile(r'<span[^>]*class=["\']description["\'][^>]*>(.*?)</span>', re.I | re.S)
SPAN_DEV_RE = re.compile(r'<span[^>]*class=["\']prfdev["\'][^>]*>(.*?)</span>', re.I | re.S)
SPAN_PRBARC_RE = re.compile(r'<span[^>]*class=["\']prbarc["\'][^>]*>(.*?)</span>', re.I | re.S)
SPAN_PRNREN_RE = re.compile(r'<span[^>]*class=["\']prnren["\'][^>]*>(.*?)</span>', re.I | re.S)
SPAN_PPDRNM_RE = re.compile(r'<span[^>]*class=["\']ppdrnm["\'][^>]*>(.*?)</span>', re.I | re.S)
SPAN_PPDRNA_RE = re.compile(r'<span[^>]*class=["\']ppdrna["\'][^>]*>(.*?)</span>', re.I | re.S)
SPAN_PPDRNW_RE = re.compile(r'<span[^>]*class=["\']ppdrnw["\'][^>]*>(.*?)</span>', re.I | re.S)
DATE_ANY_RE = re.compile(r'(\d{2}/\d{2}/\d{4})(?:\s+(\d{2}:\d{2}))?')
SUSPES_RE = re.compile(
    r'<span[^>]*class=["\']c-alert--content["\'][^>]*>\s*<span>\s*Suspendido hasta:\s*(\d{2}/\d{2}/\d{4})\s*</span>',
    re.I | re.S
)

# Visible list item parsing for renewal
LI_RE = re.compile(r'<li\b[^>]*>(.*?)</li>', re.I | re.S)
TITLE_VISIBLE_RE = re.compile(r'<h4[^>]*class=["\']lector_boxTitle["\'][^>]*>.*?<span[^>]*>(.*?)</span>', re.I | re.S)
BIB_VISIBLE_RE = re.compile(r'(?:js-evn-myLibrary-biSu|js-dn)[^>]*>\s*<span[^>]*>(.*?)</span>', re.I | re.S)
RENEW_BUTTON_RE = re.compile(r'<button[^>]*type=["\']submit["\'][^>]*>.*?<span>\s*Renovar\s+(\d+)\s+d[ií]as\s*</span>.*?</button>', re.I | re.S)

def _sniff_charset(headers, body: bytes) -> str:
    ct = ""
    try:
        ct = headers.get("Content-Type", "")
    except Exception:
        ct = ""
    m = re.search(r"charset=([A-Za-z0-9_\-]+)", ct, re.I)
    if m:
        return m.group(1).strip().lower()
    head = body[:4000].decode("ascii", errors="ignore")
    m = re.search(r'<meta[^>]+charset=["\']?([A-Za-z0-9_\-]+)', head, re.I)
    if m:
        return m.group(1).strip().lower()
    return "iso-8859-1"

def _decode_response(headers, body: bytes) -> str:
    cs = _sniff_charset(headers, body)
    try:
        return body.decode(cs, errors="replace")
    except Exception:
        return body.decode("iso-8859-1", errors="replace")

def http_open(opener, url: str, referer: Optional[str] = None) -> str:
    req = Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    if referer:
        req.add_header("Referer", referer)
    try:
        with opener.open(req, timeout=30) as r:
            b = r.read()
            return _decode_response(getattr(r, "headers", {}), b)
    except HTTPError as e:
        b = e.read()
        return _decode_response(getattr(e, "headers", {}), b)
    except URLError as e:
        return f"<html><body><h1>URLError</h1><pre>{html_mod.escape(str(e))}</pre></body></html>"

def http_post(opener, url: str, data: Dict[str, str], referer: Optional[str] = None) -> str:
    body = urlencode(data).encode("utf-8")
    req = Request(url, data=body, headers={
        "User-Agent": UA,
        "Accept": "text/html,*/*",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": BASE,
    })
    req.add_header("Referer", referer or url)
    try:
        with opener.open(req, timeout=30) as r:
            b = r.read()
            return _decode_response(getattr(r, "headers", {}), b)
    except HTTPError as e:
        b = e.read()
        return _decode_response(getattr(e, "headers", {}), b)

def dump(debug_dir: Optional[Path], user: str, label: str, html_text: str) -> None:
    if not debug_dir:
        return
    debug_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\-]+", "_", f"{user}_{label}")[:180]
    (debug_dir / f"{safe}.html").write_text(html_text, encoding="utf-8", errors="replace")

def follow_meta_refresh(opener, html_text: str) -> str:
    m = META_REFRESH_RE.search(html_text)
    if not m:
        return html_text
    target = urljoin(BASE, m.group(1).strip())
    return http_open(opener, target, referer=HOME0)

def maybe_follow_timeout_script(opener, html_text: str, referer: Optional[str]) -> Tuple[str, bool]:
    if not TIMEOUT_REPLACE_RE.search(html_text):
        return html_text, False
    m = TIMEOUT_VAR_URL_RE.search(html_text)
    if not m:
        return html_text, False
    target = urljoin(BASE, m.group(1).strip())
    nxt = http_open(opener, target, referer=referer)
    return nxt, True

def extract_token_path(html_text: str) -> Optional[str]:
    m = HCGI_SPAN_RE.search(html_text)
    if m:
        return html_mod.unescape(m.group(1)).strip()
    m2 = ABNETOP_PATH_RE.search(html_text)
    if m2:
        return html_mod.unescape(m2.group(1)).strip()
    return None

def _extract_inputs(html_text: str) -> Dict[str, str]:
    params: Dict[str, str] = {}
    for tag in INPUT_RE.findall(html_text):
        nm = NAME_RE.search(tag)
        if not nm:
            continue
        name = html_mod.unescape(nm.group(1))
        vm = VALUE_RE.search(tag)
        val = html_mod.unescape(vm.group(1)) if vm else ""
        params[name] = val
    return params

def open_login_page(opener, base_dyn: str) -> str:
    candidates = [
        base_dyn + "?ACC=101",
        base_dyn + "?ACC=199&httprequest=1",
        base_dyn + "?ACC=201&httprequest=1",
        base_dyn + "?ACC=199",
        base_dyn + "?ACC=201",
        base_dyn,
    ]
    last = ""
    for url in candidates:
        html_txt = http_open(opener, url, referer=HOME1)
        last = html_txt
        if ('name="leidPopup"' in html_txt and 'name="lepassPopup"' in html_txt) or ('name="leid"' in html_txt and 'name="lepass"' in html_txt):
            return html_txt
    return last

def parse_login_form(html_text: str) -> Tuple[str, Dict[str, str], str, str]:
    for form_html in FORM_ANY_RE.findall(html_text):
        has_popup = ('name="leidPopup"' in form_html and 'name="lepassPopup"' in form_html)
        has_plain = ('name="leid"' in form_html and 'name="lepass"' in form_html)
        if not (has_popup or has_plain):
            continue
        action_m = ACTION_RE.search(form_html)
        action = html_mod.unescape(action_m.group(1)) if action_m else ""
        params = _extract_inputs(form_html)
        return (action, params, "leid", "lepass") if has_plain else (action, params, "leidPopup", "lepassPopup")
    if 'name="leid"' in html_text and 'name="lepass"' in html_text:
        return "", _extract_inputs(html_text), "leid", "lepass"
    if 'name="leidPopup"' in html_text and 'name="lepassPopup"' in html_text:
        return "", _extract_inputs(html_text), "leidPopup", "lepassPopup"
    raise RuntimeError("Formulari no trobat (revisa debug_dumps/*_04_login_page.html)")

def extract_full_name(html_text: str) -> str:
    v = VARJSON_LECTOR_RE.search(html_text)
    if v:
        block = v.group(0)
        n = LENOMB_RE.search(block)
        a = LEAPEL_RE.search(block)
        parts = []
        if n:
            parts.append(" ".join(html_mod.unescape(n.group(1)).split()))
        if a:
            parts.append(" ".join(html_mod.unescape(a.group(1)).split()))
        full = " ".join([p for p in parts if p]).strip()
        if full:
            return full
    m = LOGIN_BLOCK_RE.search(html_text)
    if m:
        inner = m.group(1)
        for s in QHD_RE.findall(inner):
            cand = " ".join(html_mod.unescape(s).split())
            low = cand.lower()
            if not cand:
                continue
            if "identif" in low or "acceso" in low or "marcados" in low or "cerrar sesi" in low or "tancar sesi" in low:
                continue
            return cand
    return "(sense nom)"

def extract_mylib_url(html_text: str) -> Optional[str]:
    m = LOGIN_BLOCK_RE.search(html_text)
    if m:
        inner = m.group(1)
        mm = MYLIB_HREF_RE.search(inner)
        if mm:
            return urljoin(BASE, html_mod.unescape(mm.group(1)))
    mm = MYLIB_HREF_RE.search(html_text)
    if mm:
        return urljoin(BASE, html_mod.unescape(mm.group(1)))
    return None

def extract_suspensio(mylib_html: str) -> Optional[str]:
    m = SUSPES_RE.search(mylib_html)
    if not m:
        return None
    return m.group(1)

def _clean_title(t: str) -> str:
    t = " ".join((t or "").split())
    t = re.sub(r"\s*/\s*$", "", t)
    return t.strip() or "(sense títol)"

def extract_loans(mylib_html: str) -> List[Prestec]:
    prestecs: List[Prestec] = []
    today = datetime.now(TZ).date()
    for block in VARJSON_ITEM_RE.findall(mylib_html):
        tit_m = SPAN_TIT_RE.search(block)
        bib_m = SPAN_DESC_RE.search(block)
        dev_m = SPAN_DEV_RE.search(block)
        if not dev_m:
            continue
        tit = _clean_title(html_mod.unescape(tit_m.group(1)) if tit_m else "")
        bib = html_mod.unescape(bib_m.group(1)).strip() if bib_m else "(sense biblioteca)"
        dev = html_mod.unescape(dev_m.group(1)).strip()

        prbarc_m = SPAN_PRBARC_RE.search(block)
        prnren_m = SPAN_PRNREN_RE.search(block)
        ppdrnm_m = SPAN_PPDRNM_RE.search(block)
        ppdrna_m = SPAN_PPDRNA_RE.search(block)
        ppdrnw_m = SPAN_PPDRNW_RE.search(block)

        dm = DATE_ANY_RE.search(dev)
        if not dm:
            continue
        dev_norm = dm.group(1) + " " + (dm.group(2) or "23:59")
        try:
            dtn = datetime.strptime(dev_norm, "%d/%m/%Y %H:%M")
        except Exception:
            continue
        venc = dtn.replace(tzinfo=TZ)
        dies = (venc.date() - today).days
        prestecs.append(Prestec(
            titol=tit,
            biblioteca=bib,
            venciment=venc,
            dies_restants=dies,
            prbarc=html_mod.unescape(prbarc_m.group(1)).strip() if prbarc_m else "",
            finestra_renovacio_dies=int(ppdrna_m.group(1)) if ppdrna_m and ppdrna_m.group(1).isdigit() else None,
            max_renovacions=int(ppdrnm_m.group(1)) if ppdrnm_m and ppdrnm_m.group(1).isdigit() else None,
            renovacions_fetes=int(prnren_m.group(1)) if prnren_m and prnren_m.group(1).isdigit() else None,
        ))
    return prestecs

def extract_visible_renew_forms(mylib_html: str, mylib_url: str) -> Dict[str, Tuple[str, Dict[str, str], int]]:
    """
    Mapa:
      prbarc -> (form_action_url, params, dies_renovacio)
    Basat en la llista visible amb <li data-prbarc="..."> i botó 'Renovar X días'
    """
    out: Dict[str, Tuple[str, Dict[str, str], int]] = {}
    for li in LI_RE.findall(mylib_html):
        if "Renovar" not in li:
            continue
        idm = re.search(r'data-prbarc=["\']([^"\']+)["\']', li, re.I)
        rm = RENEW_BUTTON_RE.search(li)
        if not (idm and rm):
            continue
        prbarc = html_mod.unescape(idm.group(1)).strip()

        # form enclosing the button
        fm = FORM_ANY_RE.search(li)
        if not fm:
            continue
        form_html = fm.group(0)
        action_m = ACTION_RE.search(form_html)
        action = html_mod.unescape(action_m.group(1)) if action_m else ""
        params = _extract_inputs(form_html)
        form_url = urljoin(mylib_url, action) if action else mylib_url
        dies_ren = int(rm.group(1))
        out[prbarc] = (form_url, params, dies_ren)
    return out

def merge_renew_info(prestecs: List[Prestec], renew_map: Dict[str, Tuple[str, Dict[str, str], int]]) -> None:
    for p in prestecs:
        if p.prbarc and p.prbarc in renew_map:
            p.renovable = True
            p.estat = "Renovable"
            _form_url, _params, dies_ren = renew_map[p.prbarc]
            p.finestra_renovacio_dies = dies_ren
        else:
            p.renovable = False
            # Si encara està fora de finestra, no és "no renovable", sinó "encara no renovable"
            if p.finestra_renovacio_dies is not None and p.dies_restants > p.finestra_renovacio_dies:
                p.estat = f"Renovable a {p.finestra_renovacio_dies} dies"
            elif p.max_renovacions is not None and p.renovacions_fetes is not None and p.renovacions_fetes >= p.max_renovacions:
                p.estat = "No renovable"
            else:
                p.estat = "No renovable"


def try_auto_renew(opener, prestecs: List[Prestec], renew_map: Dict[str, Tuple[str, Dict[str, str], int]], mylib_url: str) -> bool:
    renewed_any = False
    for p in prestecs:
        if p.dies_restants > 2:
            continue
        if not p.prbarc or p.prbarc not in renew_map:
            continue
        form_url, params, _dies_ren = renew_map[p.prbarc]
        http_post(opener, form_url, params, referer=mylib_url)
        renewed_any = True
    return renewed_any

def build_statuses(old_prestecs: List[Prestec], new_prestecs: List[Prestec], old_renew_map: Dict[str, Tuple[str, Dict[str, str], int]], new_renew_map: Dict[str, Tuple[str, Dict[str, str], int]]) -> None:
    old_by_prbarc = {p.prbarc: p for p in old_prestecs if p.prbarc}

    for p in new_prestecs:
        prev = old_by_prbarc.get(p.prbarc)

        if prev:
            p.finestra_renovacio_dies = prev.finestra_renovacio_dies
            p.max_renovacions = prev.max_renovacions
            p.renovacions_fetes = prev.renovacions_fetes

        if p.prbarc and p.prbarc in new_renew_map:
            p.renovable = True
            _form_url, _params, dies_ren = new_renew_map[p.prbarc]
            p.finestra_renovacio_dies = dies_ren
            p.estat = "Renovable"
        else:
            p.renovable = False

            if p.finestra_renovacio_dies is not None and p.dies_restants > p.finestra_renovacio_dies:
                p.estat = f"Renovable a {p.finestra_renovacio_dies} dies"
            elif (
                p.max_renovacions is not None
                and p.renovacions_fetes is not None
                and p.renovacions_fetes >= p.max_renovacions
            ):
                p.estat = "No renovable"
            else:
                p.estat = "No renovable"

        if prev and p.venciment > prev.venciment:
            p.renovat_auto = True
            p.estat = "Renovat automàticament"


def _report_sort_key(rep: UserReport):
    if rep.prestecs:
        min_days = min(p.dies_restants for p in rep.prestecs)
        return (0, min_days, rep.full_name.lower(), rep.user_id)
    return (1, 999999, rep.full_name.lower(), rep.user_id)

def _fmt_dt(dt: datetime) -> str:
    return dt.strftime("%d/%m/%Y %H:%M")

def fetch_user(user: str, pwd: str, debug_dir: Optional[Path]) -> UserReport:
    cj = CookieJar()
    opener = build_opener(HTTPCookieProcessor(cj))

    h0 = http_open(opener, HOME0)
    dump(debug_dir, user, "01_home0_abnopac_raw", h0)
    h0r = follow_meta_refresh(opener, h0)
    dump(debug_dir, user, "02_home0_after_meta", h0r)

    h1 = http_open(opener, HOME1, referer=HOME0)
    dump(debug_dir, user, "03_home1_abnetop", h1)

    token_path = extract_token_path(h1) or extract_token_path(h0r)
    if not token_path:
        return UserReport(user_id=user, full_name="(sense nom)", prestecs=[], suspes_fins=None, error="Token no trobat")

    base_dyn = urljoin(BASE, token_path)

    login_page = open_login_page(opener, base_dyn)
    dump(debug_dir, user, "04_login_page", login_page)

    try:
        action, params, user_field, pass_field = parse_login_form(login_page)
    except Exception as e:
        return UserReport(user_id=user, full_name="(sense nom)", prestecs=[], suspes_fins=None, error=str(e))

    params[user_field] = user
    params[pass_field] = pwd
    post_url = urljoin(base_dyn, action) if action else base_dyn

    post_resp = http_post(opener, post_url, params, referer=base_dyn)
    dump(debug_dir, user, "05_post_resp", post_resp)

    home_candidates = [
        base_dyn + "?ACC=101",
        base_dyn,
    ]
    home_post = ""
    full_name = "(sense nom)"
    for idx, url in enumerate(home_candidates, 1):
        home_post = http_open(opener, url, referer=post_url)
        nxt, followed = maybe_follow_timeout_script(opener, home_post, referer=post_url)
        if followed:
            dump(debug_dir, user, f"06a_timeout_follow_{idx}", nxt)
            home_post = http_open(opener, url, referer=post_url)
        dump(debug_dir, user, f"06_home_after_login_dyn_{idx}", home_post)

        cand_name = extract_full_name(home_post)
        if cand_name != "(sense nom)":
            full_name = cand_name

        if "ACC=210" in home_post or MYLIB_HREF_RE.search(home_post):
            break

    mylib_url = extract_mylib_url(home_post)
    if not mylib_url:
        return UserReport(user_id=user, full_name=full_name, prestecs=[], suspes_fins=None, error="No s'ha trobat Mi biblioteca (ACC=210) post-login")

    mylib = http_open(opener, mylib_url, referer=base_dyn)
    dump(debug_dir, user, "07_mylib_before_renew", mylib)

    if full_name == "(sense nom)":
        cand_name = extract_full_name(mylib)
        if cand_name != "(sense nom)":
            full_name = cand_name

    suspes_fins = extract_suspensio(mylib)
    prestecs_before = extract_loans(mylib)
    renew_map_before = extract_visible_renew_forms(mylib, mylib_url)
    merge_renew_info(prestecs_before, renew_map_before)

    # auto-renew due soon
    renewed_any = try_auto_renew(opener, prestecs_before, renew_map_before, mylib_url)

    if renewed_any:
        mylib_after = http_open(opener, mylib_url, referer=base_dyn)
        dump(debug_dir, user, "08_mylib_after_renew", mylib_after)
    else:
        mylib_after = mylib

    prestecs_after = extract_loans(mylib_after)
    renew_map_after = extract_visible_renew_forms(mylib_after, mylib_url)
    build_statuses(prestecs_before, prestecs_after, renew_map_before, renew_map_after)

    return UserReport(user_id=user, full_name=full_name, prestecs=prestecs_after, suspes_fins=suspes_fins, error=None)

def build_html_report(reports: List[UserReport], out_path: Path) -> None:
    now = datetime.now(TZ).strftime("%d/%m/%Y %H:%M")
    ordered_reports = sorted(reports, key=_report_sort_key)
    rows = []
    for rep in ordered_reports:
        badge = '<span class="badge text-bg-secondary">sense préstecs</span>'
        if rep.error:
            badge = f'<span class="badge text-bg-danger">error</span> {html_mod.escape(rep.error)}'
        elif rep.prestecs:
            badge = f'<span class="badge text-bg-success">{len(rep.prestecs)} préstecs</span>'

        suspensio_html = ""
        if rep.suspes_fins:
            suspensio_html = f'<div class="alert alert-warning py-2 mb-3">Suspés fins a: <strong>{html_mod.escape(rep.suspes_fins)}</strong></div>'

        user_header = f"""
        <div class="card shadow-sm mb-4">
          <div class="card-header d-flex align-items-center justify-content-between">
            <div>
              <div class="h5 mb-0">{html_mod.escape(rep.full_name)}</div>
              <div class="text-muted small">Usuari: {html_mod.escape(rep.user_id)}</div>
            </div>
            <div>{badge}</div>
          </div>
          <div class="card-body">
            {suspensio_html}
        """
        if rep.prestecs:
            user_header += """
            <div class="table-responsive">
              <table class="table table-sm align-middle">
                <thead>
                  <tr>
                    <th>Títol</th>
                    <th>Biblioteca</th>
                    <th>Venciment</th>
                    <th>Estat</th>
                    <th class="text-end">Dies</th>
                  </tr>
                </thead>
                <tbody>
            """
            for p in sorted(rep.prestecs, key=lambda x: (x.dies_restants, x.venciment, x.titol.lower())):
                cls = ""
                if p.estat == "Renovat automàticament":
                    cls = "table-success"
                elif p.estat == "No renovable":
                    cls = "table-secondary"
                elif p.dies_restants in (3, 4):
                    cls = "table-warning"
                elif p.dies_restants <= 2:
                    cls = "table-danger"
                user_header += f"""
                  <tr class="{cls}">
                    <td>{html_mod.escape(p.titol)}</td>
                    <td>{html_mod.escape(p.biblioteca)}</td>
                    <td>{html_mod.escape(_fmt_dt(p.venciment))}</td>
                    <td>{html_mod.escape(p.estat or '')}</td>
                    <td class="text-end">{p.dies_restants}</td>
                  </tr>
                """
            user_header += """
                </tbody>
              </table>
            </div>
            """
        else:
            user_header += '<div class="text-muted">(sense préstecs)</div>'

        user_header += """
          </div>
        </div>
        """
        rows.append(user_header)

    html_doc = f"""<!doctype html>
<html lang="ca">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>XLPV — Préstecs</title>
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
</head>
<body class="bg-light">
  <nav class="navbar navbar-dark bg-dark mb-4">
    <div class="container">
      <span class="navbar-brand mb-0 h1">XLPV — Préstecs</span>
      <span class="navbar-text text-white-50 small">Generat: {html_mod.escape(now)}</span>
    </div>
  </nav>
  <main class="container">
    {''.join(rows)}
  </main>
</body>
</html>
"""
    out_path.write_text(html_doc, encoding="utf-8")

def main(argv: List[str]) -> int:
    # Les pàgines de depuració contenen dades personals: només si es demana --debug
    debug_dir = Path("debug_dumps") if "--debug" in argv else None
    config_path = None
    if "--config" in argv:
        try:
            config_path = Path(argv[argv.index("--config") + 1])
        except Exception:
            print("ERROR: cal indicar un fitxer després de --config", file=sys.stderr)
            return 2

    html_out = Path("xlpv_report.html")
    if "--html" in argv:
        try:
            html_out = Path(argv[argv.index("--html") + 1])
        except Exception:
            print("ERROR: cal indicar un fitxer després de --html", file=sys.stderr)
            return 2

    reports: List[UserReport] = []

    try:
        usuaris = load_users_from_config(config_path)
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    for user, pwd in usuaris.items():
        rep = fetch_user(user, pwd, debug_dir)
        reports.append(rep)

        print("=" * 80)
        if rep.error:
            print(f"Usuari: {rep.user_id} ({rep.full_name})")
            print(f"(error: {rep.error})")
            continue

        print(f"Usuari: {rep.user_id} ({rep.full_name})")
        if rep.suspes_fins:
            print(f"[SUSPÉS fins a {rep.suspes_fins}]")

        if not rep.prestecs:
            print("(sense préstecs)")
            continue

        print(f"\n{'TÍTOL':70}  {'BIBLIOTECA':20}  {'VENÇ':16}  {'ESTAT':24}  {'DIES'}")
        ordered_prestecs = sorted(rep.prestecs, key=lambda p: (p.dies_restants, p.venciment, p.titol.lower()))
        for p in ordered_prestecs:
            print(f"{p.titol[:70]:70}  {p.biblioteca[:20]:20}  {_fmt_dt(p.venciment):16}  {p.estat[:24]:24}  {p.dies_restants:4}")

    build_html_report(reports, html_out)
    print("\n[OK] Report HTML generat correctament")

    return 0

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
