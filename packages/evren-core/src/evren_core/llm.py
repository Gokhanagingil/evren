"""Dil modeli istemcileri (Z1.7, ADR-0072). Evren modele bağlı değildir: onaylı model kurumda seçilir (U10).

* ``TemplateModel``: model değil, kurallı şablon "simülatörü". Geliştirme, test ve önizlemede yapay zekâ akışını (kapı,
  istem, yanıt denetimi, öneri kaydı) uçtan uca çalıştırır; yanıtı ``match_explain.suggest`` ile ya da en güçlü
  kurallı anomali ipucuyla üretir (ADR-0073). Kimliği
  ``evren-sablon``; politikada onaylı model olarak görünmesi gerekir (tohumda var, üretimde kaldırılabilir).
* ``OpenAICompatibleModel``: şirket içi model sunucularının çoğunun konuştuğu ``POST {url}/v1/chat/completions``
  sözleşmesi (vLLM, Ollama, Azure OpenAI uyumlu uçlar). Anahtar dosyadan, her istekte okunur; yönlendirme izlenmez;
  HTTP yalnız açıkça izin verilirse; sıcaklık 0; yanıt uzunluğu sınırlı. Yanıt metni günlüğe yazılmaz.

Çekirdekte modele dokunan tek modül budur.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from .connectors.http import HttpClient, HttpError, Transport, UrllibTransport, read_secret

__all__ = ["ModelClient", "ModelError", "OpenAICompatibleModel", "TemplateModel"]

MAX_TOKENS = 400


class ModelError(RuntimeError):
    """Model çağrısı yapılamadı (ağ, kimlik, biçim). İleti sır ve model çıktısı içermez."""


class ModelClient(Protocol):
    model_id: str

    def complete(self, system: str, user: str) -> str: ...


@dataclass
class TemplateModel:
    """Kurallı şablon simülatörü (model değil). Kullanıcı içeriğindeki olgulardan ``suggest`` ile yanıt üretir."""

    model_id: str = "evren-sablon"
    calls: int = 0

    def complete(self, system: str, user: str) -> str:
        from .match_explain import FIELDS, Candidate, Facts, suggest

        self.calls += 1
        doc = json.loads(user)
        if "soru" in doc and "sozluk" in doc:  # doğal dille sorgu (ADR-0074): kurallı ayrıştırmanın planı
            from .nl_query import interpret, vocabulary_from_prompt
            plan = interpret(str(doc["soru"]), vocabulary_from_prompt(doc["sozluk"]))
            return json.dumps({"class": plan.cls, "scope": plan.scope, "source": plan.source, "text": plan.text,
                               "conditions": [{"field": c.field, "op": c.op, "value": c.value} for c in plan.conditions],
                               "rationale": "Şablon simülatörü (model değil): kurallı ayrıştırmayla aynı plan."},
                              ensure_ascii=False)
        if "ipuclari" in doc:  # anomali açıklaması (ADR-0073): en güçlü kurallı ipucunu seçer
            hs = doc.get("ipuclari") or []
            if not hs:
                return json.dumps({"hypothesis": "unsure", "rationale": "Şablon simülatörü (model değil): kurallı "
                                   "ipucu yok, karar için kanıtı inceleyin."}, ensure_ascii=False)
            top = hs[0]
            return json.dumps({"hypothesis": top["id"], "rationale": "Şablon simülatörü (model değil): en güçlü kurallı "
                               f"ipucu seçildi — {top['ipucu']} (güven {str(top.get('guven', '')).lower()})."},
                              ensure_ascii=False)
        k = doc.get("kayit") or {}
        names = {label: key for key, (label, _strong) in FIELDS.items()}
        cands = []
        for c in doc.get("adaylar") or []:
            cand = Candidate(c["ci_sys_id"], c.get("ad") or "", c.get("sinif") or "", c.get("olasilik"), [])
            cand.agree = [names[x] for x in c.get("uyusan") or [] if x in names]
            cand.conflict = [(names[x["alan"]], str(x.get("kayit")), str(x.get("ci"))) for x in c.get("celisen") or []
                             if x.get("alan") in names]
            cands.append(cand)
        f = Facts("review", k.get("kaynak") or "", k.get("sinif") or "", k.get("neden") or "", [],
                  dict(k.get("alanlar") or {}), cands, [])
        s = suggest(f)
        return json.dumps({"decision": s["decision"], "ci_sys_id": s["ci_sys_id"],
                           "rationale": "Şablon simülatörü (model değil): " + " ".join(s["reasons"])},
                          ensure_ascii=False)


class OpenAICompatibleModel:
    def __init__(self, base_url: str, model: str, *, key_file: str | None = None, ca_file: str | None = None,
                 allow_http: bool = False, timeout: float = 30.0, transport: Transport | None = None) -> None:
        self.model_id = model
        self._key_file = key_file
        self.http = HttpClient(base_url, transport=transport or UrllibTransport(
            ca_file=ca_file, allow_http=allow_http, follow_redirects=False), timeout=timeout, retries=0)

    def __repr__(self) -> str:
        return f"OpenAICompatibleModel({self.http.base_url!r}, {self.model_id!r})"

    def complete(self, system: str, user: str) -> str:
        headers = {"User-Agent": "evren-llm/1"}
        if self._key_file:
            headers["Authorization"] = "Bearer " + read_secret(self._key_file, "Dil modeli anahtarı")
        body: dict[str, Any] = {"model": self.model_id, "temperature": 0, "max_tokens": MAX_TOKENS,
                                "response_format": {"type": "json_object"},
                                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        try:
            resp = self.http.request("POST", "/v1/chat/completions", body, extra=headers)
            data = resp.json()
        except HttpError as exc:
            raise ModelError(f"Dil modeline ulaşılamadı: {type(exc).__name__}") from None
        try:
            return str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError):
            raise ModelError("Dil modeli yanıtı beklenen biçimde değil.") from None
