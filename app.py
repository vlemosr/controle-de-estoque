#!/usr/bin/env python3
"""
Sistema de Cadastro e Estoque de Cachaças
Servidor web leve em Python (biblioteca padrão) + SQLite.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import socket
import sqlite3
import threading
import webbrowser
from contextlib import contextmanager
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "cachacas.db"
INDEX_PATH = BASE_DIR / "index.html"

DB_LOCK = threading.Lock()

MADEIRAS_VALIDAS = (
    "Umburana",
    "Carvalho",
    "Jequitibá",
    "Bálsamo",
    "Prata",
    "Putumuju",
    "Pau-Brasil",
    "Ipê",
    "Jatobá",
    "Kit",
    "Licor",
    "Outros",
)
MADEIRAS_MAP = {
    "umburana": "Umburana",
    "carvalho": "Carvalho",
    "jequitiba": "Jequitibá",
    "jequitibá": "Jequitibá",
    "balsamo": "Bálsamo",
    "bálsamo": "Bálsamo",
    "prata": "Prata",
    "putumuju": "Putumuju",
    "pau-brasil": "Pau-Brasil",
    "pau brasil": "Pau-Brasil",
    "ipe": "Ipê",
    "ipê": "Ipê",
    "jatoba": "Jatobá",
    "jatobá": "Jatobá",
    "kit": "Kit",
    "licor": "Licor",
    "outros": "Outros",
}


def normalize_madeira(value: object) -> str | None:
    if value is None:
        return ""
    if isinstance(value, list):
        raw_parts = [str(v) for v in value]
    else:
        raw_parts = str(value).split(",")

    seen: set[str] = set()
    result: list[str] = []
    for raw in raw_parts:
        part = raw.strip()
        if not part:
            continue
        canonical = MADEIRAS_MAP.get(part.lower(), part)
        key = canonical.lower()
        if key not in seen:
            seen.add(key)
            result.append(canonical)

    joined = ", ".join(result)
    if len(joined) > 180:
        return None
    return joined


def parse_ml(value: object) -> tuple[bool, int | None]:
    if value is None or str(value).strip() == "":
        return True, None
    try:
        ml = int(value)
    except (TypeError, ValueError):
        return False, None
    if ml <= 0 or ml > 100_000:
        return False, None
    return True, ml


def parse_teor(value: object) -> tuple[bool, float | None]:
    if value is None:
        return True, None
    raw = str(value).strip().replace("%", "").replace(",", ".")
    if not raw:
        return True, None
    try:
        teor = round(float(raw), 1)
    except (TypeError, ValueError):
        return False, None
    if teor <= 0 or teor > 100:
        return False, None
    return True, teor


def format_teor_csv(value: float | None) -> str:
    if value is None:
        return ""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.1f}".replace(".", ",")


@contextmanager
def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    with DB_LOCK:
        with get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cachacas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL,
                    madeira TEXT NOT NULL DEFAULT '',
                    ml INTEGER DEFAULT NULL CHECK (ml IS NULL OR ml > 0),
                    teor_alcoolico REAL DEFAULT NULL CHECK (teor_alcoolico IS NULL OR (teor_alcoolico > 0 AND teor_alcoolico <= 100)),
                    quantidade INTEGER NOT NULL DEFAULT 0 CHECK (quantidade >= 0),
                    observacao TEXT NOT NULL DEFAULT '',
                    criado_em TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                )
                """
            )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(cachacas)").fetchall()
            }
            if "madeira" not in cols:
                conn.execute("ALTER TABLE cachacas ADD COLUMN madeira TEXT NOT NULL DEFAULT ''")
            if "ml" not in cols:
                conn.execute("ALTER TABLE cachacas ADD COLUMN ml INTEGER DEFAULT NULL")
            if "teor_alcoolico" not in cols:
                conn.execute("ALTER TABLE cachacas ADD COLUMN teor_alcoolico REAL DEFAULT NULL")

            conn.execute("DROP INDEX IF EXISTS idx_cachacas_nome_nocase")
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_cachacas_unique_item
                ON cachacas (LOWER(TRIM(nome)), LOWER(TRIM(madeira)), COALESCE(ml, 0))
                """
            )
            conn.commit()


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "nome": row["nome"],
        "madeira": row["madeira"],
        "ml": row["ml"],
        "teor_alcoolico": row["teor_alcoolico"],
        "quantidade": row["quantidade"],
        "observacao": row["observacao"],
        "criado_em": row["criado_em"],
        "atualizado_em": row["atualizado_em"],
    }


class CachacaHandler(BaseHTTPRequestHandler):
    server_version = "CachacaEstoque/1.0"

    def log_message(self, format: str, *args) -> None:
        # Log conciso no terminal
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {self.address_string()} - {format % args}")

    def send_json(self, status: int, payload: dict | list) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "Cabeçalho Content-Length inválido."})
            return None

        if length <= 0:
            return {}
        if length > 1_000_000:
            self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"erro": "Requisição muito grande."})
            return None

        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "JSON inválido."})
            return None

        if not isinstance(data, dict):
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "O corpo da requisição deve ser um objeto JSON."})
            return None
        return data

    def parse_item_id(self, path: str) -> int | None:
        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "cachacas":
            try:
                item_id = int(parts[2])
                if item_id > 0:
                    return item_id
            except ValueError:
                return None
        return None

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            if not INDEX_PATH.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "index.html não encontrado.")
                return
            content = INDEX_PATH.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(content)
            return

        if path == "/api/cachacas":
            params = parse_qs(parsed.query)
            busca = params.get("q", [""])[0].strip()
            with DB_LOCK:
                with get_connection() as conn:
                    if busca:
                        like = f"%{busca}%"
                        rows = conn.execute(
                            """
                            SELECT * FROM cachacas
                            WHERE LOWER(nome) LIKE LOWER(?)
                               OR LOWER(madeira) LIKE LOWER(?)
                               OR LOWER(observacao) LIKE LOWER(?)
                               OR CAST(COALESCE(ml, '') AS TEXT) LIKE ?
                               OR CAST(COALESCE(teor_alcoolico, '') AS TEXT) LIKE ?
                            ORDER BY LOWER(nome) ASC
                            """,
                            (like, like, like, like, like),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT * FROM cachacas ORDER BY LOWER(nome) ASC"
                        ).fetchall()
            self.send_json(HTTPStatus.OK, {"itens": [row_to_dict(r) for r in rows]})
            return

        if path == "/api/export":
            with DB_LOCK:
                with get_connection() as conn:
                    rows = conn.execute(
                        """
                        SELECT nome, madeira, ml, teor_alcoolico, quantidade, observacao, criado_em, atualizado_em
                        FROM cachacas
                        ORDER BY LOWER(nome) ASC
                        """
                    ).fetchall()
            buffer = io.StringIO()
            # BOM UTF-8 para abrir com acentos corretos no Excel
            buffer.write("\ufeff")
            writer = csv.writer(buffer, delimiter=";")
            writer.writerow(["Nome", "Madeira / Tipo", "Volume (ml)", "Teor alcoólico (%)", "Quantidade", "Observação", "Criado em", "Atualizado em"])
            for r in rows:
                writer.writerow([
                    r["nome"],
                    r["madeira"],
                    r["ml"] if r["ml"] is not None else "",
                    format_teor_csv(r["teor_alcoolico"]),
                    r["quantidade"],
                    r["observacao"],
                    r["criado_em"],
                    r["atualizado_em"],
                ])
            data = buffer.getvalue().encode("utf-8")
            filename = f"estoque-cachacas-{datetime.now().strftime('%Y-%m-%d')}.csv"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self.send_json(HTTPStatus.NOT_FOUND, {"erro": "Rota não encontrada."})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/cachacas":
            self.send_json(HTTPStatus.NOT_FOUND, {"erro": "Rota não encontrada."})
            return

        data = self.read_json_body()
        if data is None:
            return

        nome = str(data.get("nome", "")).strip()
        if not nome:
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "Informe o nome da cachaça."})
            return
        if len(nome) > 120:
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "O nome pode ter no máximo 120 caracteres."})
            return

        madeira = normalize_madeira(data.get("madeira", ""))
        if madeira is None:
            self.send_json(
                HTTPStatus.BAD_REQUEST,
                {"erro": "O campo madeira/tipo pode ter no máximo 180 caracteres."},
            )
            return

        ml_ok, ml = parse_ml(data.get("ml"))
        if not ml_ok:
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "Informe um volume em ml válido (número inteiro maior que 0)."})
            return

        teor_ok, teor_alcoolico = parse_teor(data.get("teor_alcoolico"))
        if not teor_ok:
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "Informe um teor alcoólico válido (entre 0,1% e 100%)."})
            return

        observacao = str(data.get("observacao", "")).strip()
        if len(observacao) > 250:
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "A observação pode ter no máximo 250 caracteres."})
            return

        raw_qtd = data.get("quantidade", 1)
        try:
            quantidade = int(raw_qtd)
        except (TypeError, ValueError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "A quantidade deve ser um número inteiro."})
            return
        if quantidade < 0:
            self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "A quantidade não pode ser negativa."})
            return

        agora = now_iso()
        with DB_LOCK:
            try:
                with get_connection() as conn:
                    cur = conn.execute(
                        """
                        INSERT INTO cachacas (nome, madeira, ml, teor_alcoolico, quantidade, observacao, criado_em, atualizado_em)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (nome, madeira, ml, teor_alcoolico, quantidade, observacao, agora, agora),
                    )
                    conn.commit()
                    row = conn.execute(
                        "SELECT * FROM cachacas WHERE id = ?", (cur.lastrowid,)
                    ).fetchone()
            except sqlite3.IntegrityError:
                detalhe = " • ".join(p for p in [madeira, f"{ml} ml" if ml else ""] if p)
                rotulo = f"{nome} ({detalhe})" if detalhe else nome
                self.send_json(
                    HTTPStatus.CONFLICT,
                    {"erro": f'Já existe uma cachaça cadastrada como "{rotulo}".'},
                )
                return

        self.send_json(HTTPStatus.CREATED, {"item": row_to_dict(row)})

    def do_PATCH(self) -> None:
        parsed = urlparse(self.path)
        item_id = self.parse_item_id(parsed.path)
        if item_id is None:
            self.send_json(HTTPStatus.NOT_FOUND, {"erro": "Rota não encontrada."})
            return

        data = self.read_json_body()
        if data is None:
            return

        with DB_LOCK:
            with get_connection() as conn:
                existing = conn.execute(
                    "SELECT * FROM cachacas WHERE id = ?", (item_id,)
                ).fetchone()
                if existing is None:
                    self.send_json(HTTPStatus.NOT_FOUND, {"erro": "Cachaça não encontrada."})
                    return

                nome = existing["nome"]
                madeira = existing["madeira"]
                ml = existing["ml"]
                teor_alcoolico = existing["teor_alcoolico"]
                observacao = existing["observacao"]
                quantidade = existing["quantidade"]

                if "nome" in data:
                    nome = str(data["nome"]).strip()
                    if not nome:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "O nome não pode ficar vazio."})
                        return
                    if len(nome) > 120:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "O nome pode ter no máximo 120 caracteres."})
                        return

                if "madeira" in data:
                    madeira = normalize_madeira(data["madeira"])
                    if madeira is None:
                        self.send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"erro": "O campo madeira/tipo pode ter no máximo 180 caracteres."},
                        )
                        return

                if "ml" in data:
                    ml_ok, ml = parse_ml(data["ml"])
                    if not ml_ok:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "Informe um volume em ml válido (número inteiro maior que 0)."})
                        return

                if "teor_alcoolico" in data:
                    teor_ok, teor_alcoolico = parse_teor(data["teor_alcoolico"])
                    if not teor_ok:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "Informe um teor alcoólico válido (entre 0,1% e 100%)."})
                        return

                if "observacao" in data:
                    observacao = str(data["observacao"]).strip()
                    if len(observacao) > 250:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "A observação pode ter no máximo 250 caracteres."})
                        return

                if "delta" in data:
                    try:
                        delta = int(data["delta"])
                    except (TypeError, ValueError):
                        self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "Delta inválido."})
                        return
                    quantidade = max(0, quantidade + delta)
                elif "quantidade" in data:
                    try:
                        quantidade = int(data["quantidade"])
                    except (TypeError, ValueError):
                        self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "A quantidade deve ser um número inteiro."})
                        return
                    if quantidade < 0:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"erro": "A quantidade não pode ser negativa."})
                        return

                agora = now_iso()
                try:
                    conn.execute(
                        """
                        UPDATE cachacas
                        SET nome = ?, madeira = ?, ml = ?, teor_alcoolico = ?, quantidade = ?, observacao = ?, atualizado_em = ?
                        WHERE id = ?
                        """,
                        (nome, madeira, ml, teor_alcoolico, quantidade, observacao, agora, item_id),
                    )
                    conn.commit()
                except sqlite3.IntegrityError:
                    detalhe = " • ".join(p for p in [madeira, f"{ml} ml" if ml else ""] if p)
                    rotulo = f"{nome} ({detalhe})" if detalhe else nome
                    self.send_json(
                        HTTPStatus.CONFLICT,
                        {"erro": f'Já existe outra cachaça cadastrada como "{rotulo}".'},
                    )
                    return

                updated = conn.execute(
                    "SELECT * FROM cachacas WHERE id = ?", (item_id,)
                ).fetchone()

        self.send_json(HTTPStatus.OK, {"item": row_to_dict(updated)})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        item_id = self.parse_item_id(parsed.path)
        if item_id is None:
            self.send_json(HTTPStatus.NOT_FOUND, {"erro": "Rota não encontrada."})
            return

        with DB_LOCK:
            with get_connection() as conn:
                cur = conn.execute("DELETE FROM cachacas WHERE id = ?", (item_id,))
                conn.commit()
                if cur.rowcount == 0:
                    self.send_json(HTTPStatus.NOT_FOUND, {"erro": "Cachaça não encontrada."})
                    return

        self.send_json(HTTPStatus.OK, {"ok": True, "id": item_id})


def find_available_port(host: str, preferred_port: int) -> int:
    for port in range(preferred_port, preferred_port + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError("Não foi possível encontrar uma porta livre.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Sistema de Cadastro e Estoque de Cachaças")
    parser.add_argument("--host", default="127.0.0.1", help="Endereço do servidor (padrão: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Porta inicial (padrão: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Não abrir o navegador automaticamente")
    args = parser.parse_args()

    init_db()
    port = find_available_port(args.host, args.port)
    url = f"http://{args.host}:{port}"

    server = ThreadingHTTPServer((args.host, port), CachacaHandler)
    print("=" * 56)
    print("  Cadastro e Estoque de Cachaças")
    print(f"  Acesse: {url}")
    print(f"  Banco SQLite: {DB_PATH}")
    print("  Pressione Ctrl+C para encerrar.")
    print("=" * 56)

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando servidor...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
