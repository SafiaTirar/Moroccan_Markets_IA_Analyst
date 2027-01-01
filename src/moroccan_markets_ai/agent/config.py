"""Choix du modèle de langage par variables d'environnement.

* ``LLM_PROVIDER`` : ``ollama`` (local, par défaut) ou ``groq`` (en ligne) ;
* ``LLM_MODEL`` : surcharge du modèle par défaut du fournisseur ;
* ``LLM_BASE_URL`` : surcharge de l'URL du serveur ;
* ``GROQ_API_KEY`` : clé Groq (jamais dans le code, un test ou un commit).

Écart au roadmap : le roadmap prévoit Llama 3.1 8B (``llama-3.1-8b-instant``)
sur Groq. Groq l'a retiré de son offre gratuite (annonce du 17 juin 2026, arrêt
le 16 août 2026) ; son remplaçant officiel est ``openai/gpt-oss-20b``, utilisé
ici par défaut. Le modèle reste un simple paramètre.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

PROVIDER_DEFAULTS: dict[str, dict[str, str | None]] = {
    # Version « instruct » : répond directement. La version « Thinking » (qwen3:4b)
    # réfléchit toujours, même avec /no_think, et met plus de 4 minutes par question.
    "ollama": {"model": "qwen3:4b-instruct", "base_url": "http://localhost:11434/v1"},
    "groq": {"model": "openai/gpt-oss-20b", "base_url": None},
}
PROVIDER_LABELS = {"ollama": "Local (Ollama)", "groq": "En ligne (Groq)"}


class LLMConfigError(ValueError):
    """Configuration du modèle invalide ou incomplète (message en français)."""


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    model: str
    base_url: str | None
    api_key: str | None = field(default=None, repr=False)  # jamais affichée

    @property
    def label(self) -> str:
        return f"{PROVIDER_LABELS[self.provider]} : {self.model}"


def settings_from_env(
    env: Mapping[str, str] | None = None, provider: str | None = None
) -> LLMSettings:
    """Réglages du modèle ; ``provider`` force le fournisseur (choix dans l'interface)."""
    env = os.environ if env is None else env
    name = (provider or env.get("LLM_PROVIDER") or "ollama").strip().lower()
    if name not in PROVIDER_DEFAULTS:
        raise LLMConfigError(
            f"LLM_PROVIDER inconnu : {name!r} (valeurs possibles : ollama, groq)."
        )
    defaults = PROVIDER_DEFAULTS[name]
    # LLM_MODEL / LLM_BASE_URL ne s'appliquent qu'au fournisseur configuré :
    # choisir l'autre fournisseur dans l'interface reprend ses valeurs par défaut.
    configured = (env.get("LLM_PROVIDER") or "ollama").strip().lower() == name
    model = (env.get("LLM_MODEL") or "").strip() if configured else ""
    base_url = (env.get("LLM_BASE_URL") or "").strip() if configured else ""
    api_key = (env.get("GROQ_API_KEY") or "").strip() or None
    if name == "groq" and not api_key:
        raise LLMConfigError(
            "Clé Groq absente : renseignez GROQ_API_KEY dans .env "
            "(ou dans les secrets Streamlit) pour utiliser le modèle en ligne."
        )
    return LLMSettings(
        provider=name,
        model=model or str(defaults["model"]),
        base_url=base_url or defaults["base_url"],
        api_key=api_key if name == "groq" else None,
    )


def build_model(settings: LLMSettings):
    """Le modèle PydanticAI correspondant aux réglages."""
    if settings.provider == "ollama":
        from pydantic_ai.models.ollama import OllamaModel
        from pydantic_ai.providers.ollama import OllamaProvider

        return OllamaModel(
            settings.model, provider=OllamaProvider(base_url=settings.base_url)
        )
    import ssl

    import httpx
    from pydantic_ai.models.groq import GroqModel
    from pydantic_ai.providers.groq import GroqProvider

    # Certificats du système (magasin Windows, ou celui du serveur de déploiement)
    # plutôt que la liste certifi : derrière un proxy ou un antivirus qui inspecte
    # le HTTPS, certifi ne reconnaît pas le certificat. La vérification reste active.
    client = httpx.AsyncClient(verify=ssl.create_default_context(), timeout=60)
    provider = GroqProvider(
        api_key=settings.api_key, base_url=settings.base_url, http_client=client
    )
    return GroqModel(settings.model, provider=provider)


LOCAL_ONLY_MESSAGE = (
    "Mode local disponible uniquement en lançant l'application sur votre ordinateur "
    "(voir le README)."
)


def local_server_available(settings: LLMSettings, timeout: float = 1.0) -> bool:
    """Vrai si le serveur Ollama répond (jamais le cas sur Streamlit Cloud)."""
    import httpx

    if settings.provider != "ollama" or not settings.base_url:
        return True
    try:
        response = httpx.get(f"{settings.base_url.rstrip('/')}/models", timeout=timeout)
    except httpx.HTTPError:
        return False
    return response.status_code == 200
