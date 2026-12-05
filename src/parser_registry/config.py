from dataclasses import dataclass
import os

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    database_url: str

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        value = os.getenv("PARSER_DATABASE_URL")
        if not value:
            raise RuntimeError("PARSER_DATABASE_URL is required")
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("PARSER_DATABASE_URL must use postgresql+psycopg")
        return cls(database_url=value)
