"""Application settings, read once from environment variables (or backend/.env).

pydantic-settings maps each field to the environment variable with the same name
in upper case (analytics_database_url <- ANALYTICS_DATABASE_URL), converts the
text to the declared type and validates it. A missing or invalid value stops the
application at startup with a clear message, instead of failing later mid-run.

Real environment variables win over backend/.env, so cloud settings override the
local file. Secrets are SecretStr: they print as '**********'.
"""

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import AliasChoices, Field, FilePath, NonNegativeFloat, PositiveInt, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.datasource import DataSourceSettings

if TYPE_CHECKING:
    from app.datasets import DatasetTemplate
    from app.llm.pricing import ModelPrice

BACKEND_DIR = Path(__file__).resolve().parents[1]

# A list written in the environment as "a,b,c" (NoDecode: not as JSON).
CommaSeparated = Annotated[list[str], NoDecode]


class ConfigError(Exception):
    """The configuration is missing or invalid. The message never contains secret values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # "GEMINI_API_KEY=" counts as not set
        populate_by_name=True,
        env_nested_delimiter="__",  # CONNECTIONS__COLLECTIONS=... fills connections["collections"]
        extra="ignore",  # .env also holds variables for scripts (DATABASE_ADMIN_URL, ...)
    )

    # -- databases --
    analytics_database_url: SecretStr = Field(description="Read-only role used by the agents.")
    app_database_url: SecretStr = Field(description="Writer role for run history (schema app).")
    # More databases, each with a read-only user of its own, e.g. one per team: CONNECTIONS__COLLECTIONS=
    # postgresql://user:password@host/database. A dataset template names the one it reads (connection =
    # "collections"); a template without it reads ANALYTICS_DATABASE_URL.
    connections: dict[str, SecretStr] = Field(default={}, repr=False)
    # -- datasets (modules/<module>/datasets/<id>.toml): each one is a schema of a database --
    datasets_dir: Path | None = None  # a folder with more templates: the data sources of this installation
    datasets: CommaSeparated = []  # the datasets this server offers, in this order; empty = every template
    default_dataset: str | None = None  # the dataset of a run that does not name one; empty = the module's choice

    # -- SQL safety --
    sql_max_rows: PositiveInt = 1000
    sql_timeout_seconds: PositiveInt = 30
    # A person approves the plan of a new analysis before any SQL is written (Orchestrator).
    plan_approval: bool = True
    plan_max_attempts: PositiveInt = 3  # plans per run (each "change it" from the reviewer is one more)
    sql_approval_mode: Literal["always"] = "always"
    sql_max_attempts: PositiveInt = 3  # SQL generations per run (guard errors, rejections, failed queries)

    # -- LLM --
    llm_provider: str = "google_genai"  # or openai_format: a server that speaks the OpenAI format (app/llm)
    llm_model: str = "gemini-flash-latest"
    llm_allowed_models: CommaSeparated = []  # empty = only llm_model
    gemini_api_key: SecretStr | None = None
    # For openai_format: the address up to /v1, a key when the server wants one, how the answer becomes
    # JSON, more fields for every call (JSON, e.g. to switch the thinking of a model off), and the
    # certificate of the company's own authority when it signed that of the server.
    llm_base_url: str | None = Field(default=None, pattern=r"^https?://")
    llm_api_key: SecretStr | None = None
    llm_answer_format: Literal["json_schema", "json_object", "text"] = "json_schema"
    llm_extra_body: dict[str, Any] = {}
    llm_ca_file: FilePath | None = None
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_max_output_tokens: PositiveInt = 8192  # per call, thinking tokens included
    # Gemini "thinking" tokens per call: 0 = off where the model allows it, -1 = the model decides.
    llm_thinking_budget: int | None = Field(default=1024, ge=-1)
    llm_timeout_seconds: PositiveInt = 180
    llm_max_retries: int = Field(default=4, ge=0, le=10)  # provider retries on 429/503 ("high demand")
    # Model fallback: when a model is overloaded (503) or out of quota (429), the call moves to the
    # next model. Empty = the other models of LLM_ALLOWED_MODELS, in their order. "none" = no fallback.
    llm_fallback_models: CommaSeparated = []
    # Retries on a model that has a fallback: few, so a busy model is left after seconds, not a minute.
    llm_retries_before_fallback: int = Field(default=1, ge=0, le=10)
    # USD per 1M tokens, [input, output], overriding the defaults in app/llm/pricing.py.
    # JSON, e.g. {"gemini-flash-latest": [1.5, 9.0]}
    llm_prices: dict[str, tuple[NonNegativeFloat, NonNegativeFloat]] = {}
    # -- budget guard --
    llm_max_tokens_per_run: PositiveInt = 50_000
    llm_daily_token_limit: PositiveInt = 500_000

    # -- API --
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["text", "json"] = "text"  # json: one JSON object per line, with run_id (production)
    max_question_length: PositiveInt = 2000
    upload_max_bytes: PositiveInt = 10 * 1024 * 1024  # largest Excel/CSV file accepted (M1 Excel Agent)
    max_concurrent_runs: int = Field(default=2, ge=1, le=20)  # worker threads; more runs wait as "pending"
    sse_poll_interval_seconds: float = Field(default=0.5, gt=0, le=10)  # how often a live stream reads new events
    # -- access (app/auth) --
    # private: everything needs a login. public_view: anybody can look, a login is needed to work.
    # open: no logins, everybody may do everything; only for development on your own machine and tests.
    access_mode: Literal["private", "public_view", "open"] = "private"
    # The pages that describe the API (/docs, /redoc, /openapi.json). They need no login and load their script
    # from the internet, so an installation at a customer has them off (install/compose.yml).
    api_docs: bool = True
    # Creates the first owner on a new installation; it opens nothing once there is one.
    # DEMO_ACCESS_CODE is its name on servers that were set up before the logins (M2).
    setup_code: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("setup_code", "demo_access_code"))
    # A browser is logged out when it is not used for so long, and in any case after the maximum.
    session_idle_hours: PositiveInt = 7 * 24
    session_max_hours: PositiveInt = 30 * 24
    # The request header in which the hosting puts the visitor's address, for the limit of wrong
    # passwords. Only a header the hosting always sets itself: X-Forwarded-For can be made up.
    client_ip_header: str | None = None
    # The activity log (app/audit): entries older than this are removed by the nightly job. Not set:
    # they are kept for ever. The database refuses less than a year.
    audit_keep_months: int | None = Field(default=None, ge=12)

    @field_validator("datasets", "llm_allowed_models", "llm_fallback_models", mode="before")
    @classmethod
    def _split_commas(cls, value):
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, value):
        return value.upper() if isinstance(value, str) else value

    @field_validator("log_format", "access_mode", mode="before")
    @classmethod
    def _lower(cls, value):
        return value.lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _default_model_is_allowed(self):
        if self.llm_allowed_models and self.llm_model not in self.llm_allowed_models:
            raise ValueError("LLM_MODEL must be one of LLM_ALLOWED_MODELS")
        return self

    @model_validator(mode="after")
    def _own_model_has_a_name(self):
        if self.llm_provider == "openai_format" and "llm_model" not in self.model_fields_set:
            raise ValueError("LLM_PROVIDER openai_format needs LLM_MODEL, the name of the model on that server")
        return self

    @property
    def has_model(self) -> bool:
        """Whether the settings of the provider are there, so that asking the model makes sense."""
        return (self.llm_base_url if self.llm_provider == "openai_format" else self.gemini_api_key) is not None

    @property
    def available_models(self) -> list[str]:
        """Models a run may ask for. The first one is the default."""
        others = [m for m in self.llm_allowed_models if m != self.llm_model]
        return [self.llm_model, *others]

    def fallback_models(self, model: str) -> list[str]:
        """The models a call moves to, in order, when `model` is overloaded or out of quota."""
        if [m.lower() for m in self.llm_fallback_models] == ["none"]:
            return []
        chain = self.llm_fallback_models or self.available_models
        return [m for m in dict.fromkeys(chain) if m != model]

    def model_price(self, model: str) -> "ModelPrice | None":
        """Price of `model` for cost estimates; None when it has no known price."""
        from app.llm.pricing import price_table  # app.llm imports this module

        return price_table(self.llm_prices).get(model)

    def data_source_settings(self, dataset: "DatasetTemplate | str") -> DataSourceSettings:
        """Settings for the Data Source of one dataset (a template or its id): the read-only role,
        the dataset's schema and views."""
        from app.datasets.catalog import data_source_settings_for, load_templates

        template = load_templates([dataset], self.datasets_dir)[0] if isinstance(dataset, str) else dataset
        url = self.connections.get(template.connection) if template.connection else self.analytics_database_url
        if url is None:  # never the usual database instead: its user reads other data
            raise ConfigError(f"Data source {template.id} reads the connection {template.connection!r}, and "
                              f"CONNECTIONS__{template.connection.upper()} is not set.")
        return data_source_settings_for(
            template, url.get_secret_value(),
            max_rows=self.sql_max_rows, timeout_seconds=self.sql_timeout_seconds,
        )


def load_settings(**overrides) -> Settings:
    """Read the settings, turning validation errors into a short, secret-free ConfigError."""
    try:
        return Settings(**overrides)
    except ValidationError as exc:
        problems = []
        for error in exc.errors(include_input=False, include_url=False):
            name = "_".join(str(part) for part in error["loc"]).upper() or "settings"
            problems.append(f"{name}: {error['msg']}")
        raise ConfigError("Invalid configuration. " + "; ".join(problems)) from None


@lru_cache
def get_settings() -> Settings:
    """The settings of this process, read once."""
    return load_settings()
