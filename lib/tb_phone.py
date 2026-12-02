#!/usr/bin/env python3
"""Phone-number research for truebearing-osint (the engine behind tb-phone).

Usage:
  tb_phone.py analyse NUMBER [REGION]     offline: what the number is, and where to look
  tb_phone.py lookup NUMBER [REGION]      paid: Twilio Lookup (current carrier, line type,
                                          US caller name); needs keys in keys.env
  tb_phone.py e164 NUMBER [REGION]        just the number in E.164 (+447911123456)
  tb_phone.py extract REGION FILE...      every phone number in text files (REGION, e.g.
                                          GB, reads numbers written without +code; "-" for none)

REGION is the country a number written without +code belongs to (ISO code).

analyse writes to the current folder (the case's result folder):
  phone.json    the analysis
  formats.txt   the number written every common way, for searching by hand
  links.txt     search-engine, messaging and country-pack searches to open
Nothing is looked up: libphonenumber's metadata ships with the package. The
carrier is the one the number range was first allocated to; numbers can be ported.

lookup asks Twilio for the line type and the carrier the number is on now (from
the mobile network, so it follows porting), and for US numbers the caller name
(CNAM). Twilio charges per request. Keys: TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN
in ~/.config/truebearing/keys.env (managed with tb-keys); they're sent in an
HTTP header, never on a command line.

extract writes numbers.csv (one row per number: how often and where it was
seen) for .txt, .csv, .json, .html, .eml, .md and similar files, and PDFs when
pdftotext is installed.

Uses the 'phonenumbers' package (True Bearing's core venv has it).
"""
import base64
import csv
import datetime
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UA = "truebearing-osint (+https://github.com/det0xgravity/truebearing-osint)"
KEYS_FILE = os.environ.get("TB_KEYS") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "truebearing", "keys.env")
GOOGLE = "https://www.google.com/search?q="

try:
    import phonenumbers
    from phonenumbers import PhoneNumberFormat as F, PhoneNumberType as T, carrier, geocoder, timezone
except ImportError:
    phonenumbers = None

# What each line type means for an investigation
TYPE_NOTES = {
    "MOBILE": "Mobile.",
    "FIXED_LINE": "Landline: tied to an address or an office.",
    "FIXED_LINE_OR_MOBILE": "Landline or mobile: this country's numbering doesn't tell them apart "
                            "(the US and Canada). A carrier lookup can.",
    "VOIP": "VoIP: often a virtual or app number, easy to get without ID and to discard.",
    "TOLL_FREE": "Toll-free: usually a business or a service line.",
    "PREMIUM_RATE": "Premium rate: the caller pays extra. Common in scams.",
    "SHARED_COST": "Shared cost: usually a business line.",
    "PERSONAL_NUMBER": "Personal (follow-me) number: forwards to another number the owner chooses.",
    "UAN": "Universal access number: a company's single national number.",
    "PAGER": "Pager.",
    "VOICEMAIL": "Voicemail access number.",
    "UNKNOWN": "Type unknown.",
}
# Ranges set aside for films, TV and examples: no real subscriber has them.
# Ofcom's drama numbers (UK) and 555-0100 to 555-0199 in any North American area code.
FICTIONAL = [
    (re.compile(r"^\+44(?:11[3-8]4960|1[2-6]14960|1914980|2079460|2896496|2920180|1632960|7700900|8081570|"
                r"9098790|3069990)\d{3}$"), "an Ofcom drama number (UK)"),
    (re.compile(r"^\+1\d{3}55501\d\d$"), "a 555-01XX number reserved for fiction (North America)"),
]
SPAM_SITES = ["800notes.com", "whocallsme.com", "shouldianswer.com", "who-called.co.uk", "tellows.com",
              "tellows.co.uk", "tellows.de", "callfilter.app"]
SOCIAL_SITES = ["facebook.com", "linkedin.com", "instagram.com", "x.com", "tiktok.com", "t.me", "vk.com"]
PASTE_SITES = ["pastebin.com", "ghostbin.site", "rentry.co", "justpaste.it", "controlc.com"]
TEXT_EXT = {".txt", ".csv", ".tsv", ".json", ".html", ".htm", ".eml", ".md", ".xml", ".log", ".vcf", ".srt", ".vtt"}


def need_lib():
    if phonenumbers is None:
        print("Phone analysis needs libphonenumber: run ./install.sh --only countries")
        sys.exit(1)


def region_arg(region):
    region = (region or "").strip().upper()
    return None if region in ("", "-", "INT") else region


def parse(raw, region=None):
    """A PhoneNumber, or SystemExit with a readable message."""
    need_lib()
    try:
        return phonenumbers.parse(raw, region_arg(region))
    except phonenumbers.NumberParseException:
        hint = "" if region_arg(region) else " Include the country code, e.g. +44 20 7946 0000."
        print("That doesn't look like a phone number." + hint)
        sys.exit(1)


def type_name(n):
    names = {v: k for k, v in vars(T).items() if isinstance(v, int)}
    return names.get(phonenumbers.number_type(n), "UNKNOWN")


def fictional(e164):
    for rx, what in FICTIONAL:
        if rx.match(e164):
            return what
    return ""


def formats(n):
    """The number written every common way, most specific first."""
    e164 = phonenumbers.format_number(n, F.E164)
    intl = phonenumbers.format_number(n, F.INTERNATIONAL)
    national = phonenumbers.format_number(n, F.NATIONAL)
    cc = str(n.country_code)
    nsn = phonenumbers.national_significant_number(n)
    ngroups = re.findall(r"\d+", national)
    igroups = re.findall(r"\d+", intl)[1:]            # without the country code
    out = [e164, intl, national]
    for sep in ("-", ".", " ", ""):
        out.append(sep.join(ngroups))
        out.append("+" + cc + " " + sep.join(igroups) if sep else "+" + cc + nsn)
    out += [("011" if cc == "1" else "00") + cc + nsn, cc + nsn, "+" + cc + "-" + "-".join(igroups), "(+" + cc + ") " + " ".join(igroups), nsn]
    if cc == "1" and len(ngroups) == 3:               # (613) 555-0142 → 1-613-555-0142
        out.append("1-" + "-".join(ngroups))
    seen, result = set(), []
    for f in out:
        f = f.strip()
        if f and f not in seen and sum(c.isdigit() for c in f) >= 6:
            seen.add(f)
            result.append(f)
    return result


def ors(variants, n=6):
    return " OR ".join(f'"{v}"' for v in variants[:n])


def google(q):
    return GOOGLE + urllib.parse.quote_plus(q)


def sites(names):
    return "(" + " OR ".join("site:" + s for s in names) + ")"


def links(n, variants):
    """(label, url) pairs: search engines, then messaging apps, then the country pack."""
    e164 = phonenumbers.format_number(n, F.E164)
    digits = e164.lstrip("+")
    # The written-out forms people actually type: national, hyphenated, international, E.164
    common = [variants[2], "-".join(re.findall(r"\d+", variants[2])), variants[1], e164]
    common = list(dict.fromkeys(common))
    q = ors(common)
    out = [("Google: every format", google(q)),
           ("Google: spam and scam reports", google(f"{q} {sites(SPAM_SITES)}")),
           ("Google: social media", google(f"{q} {sites(SOCIAL_SITES)}")),
           ("Google: documents (PDF, spreadsheets)", google(f"{q} (filetype:pdf OR filetype:xlsx OR filetype:xls "
                                                           f"OR filetype:docx OR filetype:csv)")),
           ("Google: paste sites", google(f"{q} {sites(PASTE_SITES)}")),
           ("Google: classifieds and adverts", google(f"{q} (classified OR advert OR ad OR for sale OR rent)")),
           ("Bing: every format", "https://www.bing.com/search?q=" + urllib.parse.quote_plus(q)),
           ("DuckDuckGo: every format", "https://duckduckgo.com/?q=" + urllib.parse.quote_plus(q)),
           ("Yandex: every format", "https://yandex.com/search/?text=" + urllib.parse.quote_plus(q)),
           ("WhatsApp: open a chat (shows the profile only once you're in the app)", "https://wa.me/" + digits),
           ("Telegram: t.me/+number (works when the owner lets anyone find them by number)", "https://t.me/+" + digits)]
    out += pack_links(n)
    return out


def pack_links(n):
    """The phone search of the number's country pack, if there is one."""
    region = phonenumbers.region_code_for_number(n) or phonenumbers.region_code_for_country_code(n.country_code)
    try:
        sys.path.insert(0, HERE)
        import tb_country
        packs = tb_country.load(os.environ.get("TB_COUNTRIES") or tb_country.PACKS)
    except (ImportError, OSError, ValueError):
        return []
    pack = packs.get(region or "")
    if not pack:
        return []
    out = []
    for s in pack["searches"]:
        if s.get("type") == "phone":
            fields, _ = tb_country.phone_fields(phonenumbers.format_number(n, F.E164), region)
            for link in s["links"]:
                if not link.startswith("g:"):          # its Google searches are already covered above
                    out.append((f"{pack['name']} pack: {s['label']}", tb_country.build(link, fields)))
    return out


def local_times(zones):
    try:
        from zoneinfo import ZoneInfo
    except ImportError:
        return []
    now = datetime.datetime.now(datetime.timezone.utc)
    out = []
    for z in zones:
        try:
            out.append(f"{z} ({now.astimezone(ZoneInfo(z)).strftime('%a %H:%M')} now)")
        except (KeyError, ValueError, OSError):
            out.append(z)
    return out


def analysis(n):
    e164 = phonenumbers.format_number(n, F.E164)
    kind = type_name(n)
    zones = [z for z in timezone.time_zones_for_number(n) if z != "Etc/Unknown"]
    reason = phonenumbers.is_possible_number_with_reason(n)
    reasons = {v: k for k, v in vars(phonenumbers.ValidationResult).items() if isinstance(v, int)}
    return {
        "e164": e164,
        "international": phonenumbers.format_number(n, F.INTERNATIONAL),
        "national": phonenumbers.format_number(n, F.NATIONAL),
        "valid": phonenumbers.is_valid_number(n),
        "possible": phonenumbers.is_possible_number(n),
        "length_check": reasons.get(reason, str(reason)),
        "country_code": n.country_code,
        # an invalid number has no region of its own: name the main country for its code
        "country": phonenumbers.region_code_for_number(n) or phonenumbers.region_code_for_country_code(n.country_code),
        "regions_sharing_code": phonenumbers.region_codes_for_country_code(n.country_code),
        "area": geocoder.description_for_number(n, "en"),
        "original_carrier": carrier.name_for_number(n, "en"),
        "type": kind,
        "type_note": TYPE_NOTES.get(kind, ""),
        "time_zones": zones,
        "fictional": fictional(e164),
        "analysed_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "libphonenumber": getattr(phonenumbers, "__version__", ""),
    }


def cmd_analyse(raw, region=None):
    n = parse(raw, region)
    a = analysis(n)
    variants = formats(n)
    found = links(n, variants)
    a["formats"] = variants
    a["links"] = [{"label": lbl, "url": u} for lbl, u in found]
    with open("phone.json", "w", encoding="utf-8") as fh:
        json.dump(a, fh, indent=2, ensure_ascii=False)
    with open("formats.txt", "w", encoding="utf-8") as fh:
        fh.write("\n".join(variants) + "\n")
    with open("links.txt", "w", encoding="utf-8") as fh:
        fh.write("".join(f"{u}\n" for _, u in found))

    print(f"Phone number analysis: {a['international']}")
    print(f"  Valid:            {'yes' if a['valid'] else 'NO'}"
          + ("" if a["valid"] else f" (possible: {'yes' if a['possible'] else 'no'}, length: {a['length_check']})"))
    others = [r for r in a["regions_sharing_code"] if r != a["country"]]
    print(f"  Country:          {a['country'] or 'unknown'} (+{a['country_code']}"
          + (f", shared with {len(others)} other{'s' if len(others) > 1 else ''}" if others else "") + ")")
    print(f"  Area:             {a['area'] or 'not recorded for this range'}")
    print(f"  Original carrier: {a['original_carrier'] or 'not recorded'} (numbers can be ported: "
          "Phone number → carrier lookup gives today's)")
    print(f"  Type:             {a['type']}: {a['type_note']}")
    if a["time_zones"]:
        print(f"  Time zone:        {', '.join(local_times(a['time_zones'][:4]))}"
              + (f" and {len(a['time_zones']) - 4} more" if len(a["time_zones"]) > 4 else ""))
    if a["fictional"]:
        print(f"  !! Fictional:     this is {a['fictional']}: no real subscriber has it.")
    if a["type"] in ("VOIP", "PREMIUM_RATE", "PERSONAL_NUMBER"):
        print("  !! Note:          " + a["type_note"])
    print(f"\nWritten {len(variants)} ways (formats.txt), e.g.: " + " | ".join(variants[:5]))
    print(f"{len(found)} searches to open (links.txt).")
    return 0


def cmd_e164(raw, region=None):
    print(phonenumbers.format_number(parse(raw, region), F.E164))
    return 0


# --- paid lookups -------------------------------------------------------------------------------
def keys():
    found = {}
    try:
        with open(KEYS_FILE, encoding="utf-8") as fh:
            for line in fh:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.rstrip("\n").split("=", 1)
                    if v.strip():
                        found[k.strip()] = v.strip()
    except OSError:
        pass
    return found


def save_private(name, data):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)


def twilio(e164, sid, token, fields):
    url = ("https://lookups.twilio.com/v2/PhoneNumbers/" + urllib.parse.quote(e164, safe="")
           + "?Fields=" + ",".join(fields))
    auth = base64.b64encode(f"{sid}:{token}".encode()).decode()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json",
                                               "Authorization": "Basic " + auth})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def cmd_lookup(raw, region=None):
    n = parse(raw, region)
    e164 = phonenumbers.format_number(n, F.E164)
    k = keys()
    sid, token = k.get("TWILIO_ACCOUNT_SID", ""), k.get("TWILIO_AUTH_TOKEN", "")
    if not (sid and token):
        print("Add a Twilio account SID and auth token first: main menu → API keys.")
        return 1
    fields = ["line_type_intelligence"]
    if phonenumbers.region_code_for_number(n) == "US":
        fields.append("caller_name")                   # CNAM: US numbers only
    print(f"Twilio Lookup for {e164} ({', '.join(fields)}; billed per request)")
    try:
        r = twilio(e164, sid, token, fields)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        print(f"  Twilio said HTTP {exc.code}" + (": check the SID and token (API keys)" if exc.code == 401 else "")
              + (f"\n  {body}" if body and exc.code != 401 else ""))
        return 1
    except (OSError, ValueError) as exc:
        print(f"  Network error: {exc}")
        return 1
    r["checked_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    save_private("twilio.json", r)
    print(f"  Valid:          {'yes' if r.get('valid') else 'NO'}"
          + (f" ({', '.join(r.get('validation_errors') or [])})" if r.get("validation_errors") else ""))
    lti = r.get("line_type_intelligence") or {}
    if lti.get("error_code"):
        print(f"  Line type:      not available (Twilio error {lti['error_code']})")
    elif lti:
        print(f"  Line type:      {lti.get('type') or 'unknown'}")
        print(f"  Carrier now:    {lti.get('carrier_name') or 'unknown'}"
              + (f" (MCC {lti['mobile_country_code']}, MNC {lti['mobile_network_code']})"
                 if lti.get("mobile_country_code") else ""))
        orig = carrier.name_for_number(n, "en")
        if orig and lti.get("carrier_name") and orig.split()[0].lower() not in lti["carrier_name"].lower():
            print(f"  !! Carrier:     the range was first allocated to {orig}: ported, or the same "
                  "company under another name")
    cn = r.get("caller_name") or {}
    if "caller_name" in fields:
        if cn.get("caller_name"):
            print(f"  Caller name:    {cn['caller_name']} ({cn.get('caller_type') or 'type unknown'}; "
                  "CNAM is set by the carrier or the owner: confirm it elsewhere)")
        else:
            print("  Caller name:    none on record")
    print("  Saved: twilio.json")
    return 0


# --- extraction ---------------------------------------------------------------------------------
def read_text(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        try:
            return subprocess.run(["pdftotext", "-q", "-layout", path, "-"], capture_output=True, text=True,
                                  timeout=120).stdout
        except (OSError, subprocess.SubprocessError):
            print(f"  [skip] {os.path.basename(path)}: install pdftotext (poppler-utils) to read PDFs")
            return None
    if ext not in TEXT_EXT:
        with open(path, "rb") as fh:
            if b"\0" in fh.read(4096):
                print(f"  [skip] {os.path.basename(path)}: not a text file")
                return None
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read(50 * 1024 * 1024)
    if ext in (".html", ".htm", ".xml"):
        tel = re.findall(r"(?i)\bhref\s*=\s*[\"']?tel:([^\"'>\s]+)", text)   # click-to-call links
        text = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", text)
        text = re.sub(r"<[^>]+>", " ", text) + "\n" + "\n".join(urllib.parse.unquote(t) for t in tel)
    return text


def cmd_extract(region, *files):
    need_lib()
    region = region_arg(region)
    found = {}
    for path in files:
        if not os.path.isfile(path):
            print(f"  [skip] {path}: not a file")
            continue
        text = read_text(path)
        if text is None:
            continue
        hits = 0
        for m in phonenumbers.PhoneNumberMatcher(text, region or "ZZ", leniency=phonenumbers.Leniency.VALID):
            e164 = phonenumbers.format_number(m.number, F.E164)
            row = found.setdefault(e164, {"e164": e164, "international": phonenumbers.format_number(m.number, F.INTERNATIONAL),
                                          "country": phonenumbers.region_code_for_number(m.number) or "",
                                          "type": type_name(m.number), "area": geocoder.description_for_number(m.number, "en"),
                                          "count": 0, "as_written": set(), "files": set()})
            row["count"] += 1
            row["as_written"].add(m.raw_string.strip())
            row["files"].add(os.path.basename(path))
            hits += 1
        print(f"  {os.path.basename(path)}: {hits} number{'s' if hits != 1 else ''}")
    rows = sorted(found.values(), key=lambda r: (-r["count"], r["e164"]))
    with open("numbers.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["e164", "international", "country", "type", "area", "count", "as_written", "files"])
        for r in rows:
            w.writerow([r["e164"], r["international"], r["country"], r["type"], r["area"], r["count"],
                        " | ".join(sorted(r["as_written"])), " | ".join(sorted(r["files"]))])
    print(f"\n{len(rows)} different phone numbers found"
          + ("" if region else " (only ones written with +code: choose a country to read local formats too)") + ":")
    for r in rows[:30]:
        flag = "  (fictional)" if fictional(r["e164"]) else ""
        print(f"  {r['international']:<22} {r['country']:<3} {r['type']:<21} x{r['count']}{flag}")
    if len(rows) > 30:
        print(f"  … and {len(rows) - 30} more in numbers.csv")
    return 0


def main(argv):
    cmds = {"analyse": (cmd_analyse, 1, 2), "lookup": (cmd_lookup, 1, 2), "extract": (cmd_extract, 2, 999),
            "e164": (cmd_e164, 1, 2)}
    if len(argv) < 2 or argv[1] not in cmds or not cmds[argv[1]][1] <= len(argv) - 2 <= cmds[argv[1]][2]:
        print(__doc__)
        return 2
    return cmds[argv[1]][0](*argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
