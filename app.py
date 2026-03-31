from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Literal

from flask import Flask, abort, redirect, render_template, request, url_for
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    case,
    create_engine,
    func,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


def _normalize_postgres_url(url: str) -> str:
    u = url.strip()
    if u.startswith("postgres://"):
        u = "postgresql+psycopg2://" + u[len("postgres://") :]
    elif u.startswith("postgresql://") and not u.startswith("postgresql+psycopg2://"):
        u = "postgresql+psycopg2://" + u[len("postgresql://") :]
    return u


def _engine_for_app(app: Flask):
    raw = (
        os.environ.get("DATABASE_URL")
        or os.environ.get("POSTGRES_URL")
        or os.environ.get("POSTGRES_PRISMA_URL")
    )
    if raw:
        return create_engine(_normalize_postgres_url(raw), future=True, pool_pre_ping=True)
    # Vercel serverless filesystem is read-only except /tmp.
    default_sqlite = (
        "/tmp/inventory.sqlite"
        if os.environ.get("VERCEL") == "1"
        else os.path.join(app.root_path, "inventory.sqlite")
    )
    db_path = os.environ.get("INVENTORY_DB", default_sqlite)
    return create_engine(f"sqlite:///{db_path}", future=True)


class Item(Base):
    __tablename__ = "items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_tag: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    serial_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    location: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active")  # active / retired
    quantity_on_hand: Mapped[int] = mapped_column(Integer, default=1)
    min_stock: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    transactions: Mapped[list["Transaction"]] = relationship(back_populates="item")

    __table_args__ = (
        CheckConstraint("quantity_on_hand >= 0", name="ck_items_quantity_on_hand_nonneg"),
        CheckConstraint("min_stock >= 0", name="ck_items_min_stock_nonneg"),
    )


class Person(Base):
    __tablename__ = "people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    team: Mapped[str | None] = mapped_column(String(120), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    transactions: Mapped[list["Transaction"]] = relationship(back_populates="person")


Action = Literal["checkout", "return", "adjust"]


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    action: Mapped[str] = mapped_column(String(16))
    qty: Mapped[int] = mapped_column(Integer, default=1)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    item_id: Mapped[int] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"))
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True
    )

    item: Mapped[Item] = relationship(back_populates="transactions")
    person: Mapped[Person | None] = relationship(back_populates="transactions")

    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_transactions_qty_pos"),
        CheckConstraint(
            "action in ('checkout','return','adjust')", name="ck_transactions_action_valid"
        ),
    )


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")

    engine = _engine_for_app(app)

    Base.metadata.create_all(engine)

    def session() -> Session:
        return Session(engine)

    @app.get("/")
    def home():
        return redirect(url_for("dashboard"))

    @app.get("/dashboard")
    def dashboard():
        with session() as s:
            total_items = int(s.scalar(select(func.count(Item.id))) or 0)
            active_items = int(
                s.scalar(select(func.count(Item.id)).where(Item.status == "active")) or 0
            )
            people_count = int(s.scalar(select(func.count(Person.id)).where(Person.active == 1)) or 0)
            cutoff = datetime.now(timezone.utc) - timedelta(days=30)
            tx_last_30 = int(
                s.scalar(
                    select(func.count(Transaction.id)).where(Transaction.occurred_at >= cutoff)
                )
                or 0
            )
            rows = _inventory_snapshot(s)
            low_stock_count = sum(1 for r in rows if r["available"] <= r["min_stock"])
            checked_out_total = sum(r["checked_out"] for r in rows)

        return render_template(
            "dashboard.html",
            total_items=total_items,
            active_items=active_items,
            people_count=people_count,
            tx_last_30=tx_last_30,
            low_stock_count=low_stock_count,
            checked_out_total=checked_out_total,
        )

    @app.get("/items")
    def items():
        q = (request.args.get("q") or "").strip()
        status = (request.args.get("status") or "active").strip()
        low_stock = (request.args.get("low_stock") or "").strip()

        with session() as s:
            stmt = select(Item).order_by(Item.updated_at.desc(), Item.id.desc())
            if status in {"active", "retired"}:
                stmt = stmt.where(Item.status == status)
            if q:
                like = f"%{q}%"
                stmt = stmt.where(
                    (Item.name.ilike(like))
                    | (Item.asset_tag.ilike(like))
                    | (Item.serial_number.ilike(like))
                    | (Item.category.ilike(like))
                    | (Item.location.ilike(like))
                )
            items_list = list(s.scalars(stmt).all())

            people_list = list(
                s.scalars(select(Person).where(Person.active == 1).order_by(Person.full_name)).all()
            )

            low_stock_ids: set[int] = set()
            if low_stock:
                for it in items_list:
                    outstanding = _outstanding_for_item(s, it.id)
                    available = it.quantity_on_hand - outstanding
                    if available <= it.min_stock:
                        low_stock_ids.add(it.id)

        return render_template(
            "items.html",
            q=q,
            status=status,
            low_stock=low_stock,
            items=items_list,
            people=people_list,
            low_stock_ids=low_stock_ids,
        )

    @app.get("/people")
    def people():
        q = (request.args.get("q") or "").strip()
        with session() as s:
            stmt = select(Person).order_by(Person.full_name.asc(), Person.id.asc())
            if q:
                like = f"%{q}%"
                stmt = stmt.where(
                    (Person.full_name.ilike(like))
                    | (Person.email.ilike(like))
                    | (Person.team.ilike(like))
                )
            people_list = list(s.scalars(stmt).all())
        return render_template("people.html", q=q, people=people_list)

    @app.get("/activity")
    def activity():
        with session() as s:
            txs = list(
                s.execute(
                    select(Transaction, Item, Person)
                    .join(Item, Transaction.item_id == Item.id)
                    .outerjoin(Person, Transaction.person_id == Person.id)
                    .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
                    .limit(250)
                ).all()
            )
        return render_template("activity.html", txs=txs)

    @app.get("/assignments")
    def assignments():
        with session() as s:
            people_list = list(
                s.scalars(select(Person).where(Person.active == 1).order_by(Person.full_name)).all()
            )
            rows = _assignments_snapshot(s)
        return render_template("assignments.html", people=people_list, rows=rows)

    @app.get("/reorder")
    def reorder():
        with session() as s:
            rows = [r for r in _inventory_snapshot(s) if r["available"] <= r["min_stock"]]
        return render_template("reorder.html", rows=rows)

    @app.get("/export/items.csv")
    def export_items_csv():
        import csv
        from io import StringIO
        from flask import Response

        with session() as s:
            items_list = list(s.scalars(select(Item).order_by(Item.id.asc())).all())

        out = StringIO()
        w = csv.writer(out)
        w.writerow(
            [
                "id",
                "asset_tag",
                "name",
                "category",
                "manufacturer",
                "model",
                "serial_number",
                "location",
                "status",
                "quantity_on_hand",
                "min_stock",
                "notes",
            ]
        )
        for it in items_list:
            w.writerow(
                [
                    it.id,
                    it.asset_tag or "",
                    it.name,
                    it.category or "",
                    it.manufacturer or "",
                    it.model or "",
                    it.serial_number or "",
                    it.location or "",
                    it.status,
                    it.quantity_on_hand,
                    it.min_stock,
                    it.notes or "",
                ]
            )
        return Response(
            out.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=items_export.csv"},
        )

    @app.post("/import/items.csv")
    def import_items_csv():
        import csv
        from io import StringIO

        f = request.files.get("file")
        if not f:
            abort(400, "CSV file is required")
        text = f.read().decode("utf-8", errors="ignore")
        reader = csv.DictReader(StringIO(text))

        created = 0
        updated = 0
        with session() as s:
            for row in reader:
                name = (row.get("name") or "").strip()
                if not name:
                    continue
                asset_tag = _empty_to_none(row.get("asset_tag"))
                item = None
                if asset_tag:
                    item = s.scalar(select(Item).where(Item.asset_tag == asset_tag))
                if not item:
                    item = Item(name=name)
                    s.add(item)
                    created += 1
                else:
                    updated += 1

                item.asset_tag = asset_tag
                item.name = name
                item.category = _empty_to_none(row.get("category"))
                item.manufacturer = _empty_to_none(row.get("manufacturer"))
                item.model = _empty_to_none(row.get("model"))
                item.serial_number = _empty_to_none(row.get("serial_number"))
                item.location = _empty_to_none(row.get("location"))
                item.status = (_empty_to_none(row.get("status")) or "active").strip()
                item.quantity_on_hand = _parse_int(row.get("quantity_on_hand"), default=1, min_=0)
                item.min_stock = _parse_int(row.get("min_stock"), default=0, min_=0)
                item.notes = _empty_to_none(row.get("notes"))

            s.commit()

        return render_template(
            "success_toast.html", message=f"Import done. Created {created}, updated {updated}."
        )

    # -------- HTMX / API-ish endpoints (return partial HTML) --------

    @app.post("/api/items")
    def api_items_create():
        name = (request.form.get("name") or "").strip()
        if not name:
            abort(400, "name is required")

        asset_tag = _empty_to_none(request.form.get("asset_tag"))
        with session() as s:
            it = Item(
                name=name,
                asset_tag=asset_tag,
                category=_empty_to_none(request.form.get("category")),
                manufacturer=_empty_to_none(request.form.get("manufacturer")),
                model=_empty_to_none(request.form.get("model")),
                serial_number=_empty_to_none(request.form.get("serial_number")),
                location=_empty_to_none(request.form.get("location")),
                status=_empty_to_none(request.form.get("status")) or "active",
                quantity_on_hand=_parse_int(request.form.get("quantity_on_hand"), default=1, min_=0),
                min_stock=_parse_int(request.form.get("min_stock"), default=0, min_=0),
                notes=_empty_to_none(request.form.get("notes")),
            )
            s.add(it)
            s.commit()
            s.refresh(it)
            people_list = list(
                s.scalars(select(Person).where(Person.active == 1).order_by(Person.full_name)).all()
            )
        return render_template("partials/item_row.html", item=it, people=people_list, low_stock=False)

    @app.put("/api/items/<int:item_id>")
    def api_items_update(item_id: int):
        field = (request.form.get("field") or "").strip()
        value = request.form.get("value")

        allowed = {
            "asset_tag",
            "name",
            "category",
            "manufacturer",
            "model",
            "serial_number",
            "location",
            "status",
            "quantity_on_hand",
            "min_stock",
            "notes",
        }
        if field not in allowed:
            abort(400, "invalid field")

        with session() as s:
            it = s.get(Item, item_id)
            if not it:
                abort(404)

            if field in {"quantity_on_hand", "min_stock"}:
                setattr(it, field, _parse_int(value, default=getattr(it, field), min_=0))
            elif field in {"asset_tag", "category", "manufacturer", "model", "serial_number", "location", "notes"}:
                setattr(it, field, _empty_to_none(value))
            else:
                setattr(it, field, (value or "").strip())

            s.commit()
            s.refresh(it)

            outstanding = _outstanding_for_item(s, it.id)
            available = it.quantity_on_hand - outstanding
            low_stock = available <= it.min_stock

            people_list = list(
                s.scalars(select(Person).where(Person.active == 1).order_by(Person.full_name)).all()
            )

        return render_template("partials/item_row.html", item=it, people=people_list, low_stock=low_stock)

    @app.delete("/api/items/<int:item_id>")
    def api_items_delete(item_id: int):
        with session() as s:
            it = s.get(Item, item_id)
            if not it:
                abort(404)
            s.delete(it)
            s.commit()
        return ("", 204)

    @app.post("/api/people")
    def api_people_create():
        full_name = (request.form.get("full_name") or "").strip()
        if not full_name:
            abort(400, "full_name is required")
        with session() as s:
            p = Person(
                full_name=full_name,
                email=_empty_to_none(request.form.get("email")),
                team=_empty_to_none(request.form.get("team")),
                notes=_empty_to_none(request.form.get("notes")),
                active=1,
            )
            s.add(p)
            s.commit()
            s.refresh(p)
        return render_template("partials/person_row.html", person=p)

    @app.put("/api/people/<int:person_id>")
    def api_people_update(person_id: int):
        field = (request.form.get("field") or "").strip()
        value = request.form.get("value")

        allowed = {"full_name", "email", "team", "notes", "active"}
        if field not in allowed:
            abort(400, "invalid field")

        with session() as s:
            p = s.get(Person, person_id)
            if not p:
                abort(404)
            if field == "active":
                p.active = 1 if str(value).strip() in {"1", "true", "yes", "on"} else 0
            elif field in {"email", "team", "notes"}:
                setattr(p, field, _empty_to_none(value))
            else:
                p.full_name = (value or "").strip()
            s.commit()
            s.refresh(p)
        return render_template("partials/person_row.html", person=p)

    @app.delete("/api/people/<int:person_id>")
    def api_people_delete(person_id: int):
        with session() as s:
            p = s.get(Person, person_id)
            if not p:
                abort(404)
            s.delete(p)
            s.commit()
        return ("", 204)

    @app.post("/api/checkout")
    def api_checkout():
        item_id = _parse_int(request.form.get("item_id"), default=0, min_=1)
        person_id = _parse_int(request.form.get("person_id"), default=0, min_=1)
        qty = _parse_int(request.form.get("qty"), default=1, min_=1)
        note = _empty_to_none(request.form.get("note"))

        with session() as s:
            it = s.get(Item, item_id)
            p = s.get(Person, person_id)
            if not it or not p or p.active != 1:
                abort(400, "invalid item/person")

            outstanding = _outstanding_for_item(s, it.id)
            available = it.quantity_on_hand - outstanding
            if qty > available:
                abort(400, f"not enough available (available={available})")

            tx = Transaction(action="checkout", qty=qty, note=note, item_id=it.id, person_id=p.id)
            s.add(tx)
            s.commit()
            s.refresh(it)

            outstanding = _outstanding_for_item(s, it.id)
            available = it.quantity_on_hand - outstanding
            low_stock = available <= it.min_stock

            people_list = list(
                s.scalars(select(Person).where(Person.active == 1).order_by(Person.full_name)).all()
            )

        return render_template("partials/item_row.html", item=it, people=people_list, low_stock=low_stock)

    @app.post("/api/return")
    def api_return():
        item_id = _parse_int(request.form.get("item_id"), default=0, min_=1)
        person_id = _parse_int(request.form.get("person_id"), default=0, min_=1)
        qty = _parse_int(request.form.get("qty"), default=1, min_=1)
        note = _empty_to_none(request.form.get("note"))

        with session() as s:
            it = s.get(Item, item_id)
            p = s.get(Person, person_id)
            if not it or not p:
                abort(400, "invalid item/person")

            held = _outstanding_for_person_item(s, p.id, it.id)
            if qty > held:
                abort(400, f"return exceeds held quantity (held={held})")

            tx = Transaction(action="return", qty=qty, note=note, item_id=it.id, person_id=p.id)
            s.add(tx)
            s.commit()
            s.refresh(it)

            outstanding = _outstanding_for_item(s, it.id)
            available = it.quantity_on_hand - outstanding
            low_stock = available <= it.min_stock

            people_list = list(
                s.scalars(select(Person).where(Person.active == 1).order_by(Person.full_name)).all()
            )

        return render_template("partials/item_row.html", item=it, people=people_list, low_stock=low_stock)

    @app.post("/api/adjust")
    def api_adjust():
        item_id = _parse_int(request.form.get("item_id"), default=0, min_=1)
        qty = _parse_int(request.form.get("qty"), default=0)
        note = _empty_to_none(request.form.get("note"))
        reason = _empty_to_none(request.form.get("reason")) or "adjustment"

        with session() as s:
            it = s.get(Item, item_id)
            if not it:
                abort(400, "invalid item")
            if it.quantity_on_hand + qty < 0:
                abort(400, "adjustment would make on-hand negative")

            it.quantity_on_hand = it.quantity_on_hand + qty
            tx = Transaction(
                action="adjust",
                qty=abs(qty) if qty != 0 else 1,
                note=f"{reason}: {note or ''}".strip(": "),
                item_id=it.id,
                person_id=None,
            )
            s.add(tx)
            s.commit()
            s.refresh(it)

            outstanding = _outstanding_for_item(s, it.id)
            available = it.quantity_on_hand - outstanding
            low_stock = available <= it.min_stock
            people_list = list(
                s.scalars(select(Person).where(Person.active == 1).order_by(Person.full_name)).all()
            )

        return render_template("partials/item_row.html", item=it, people=people_list, low_stock=low_stock)

    @app.errorhandler(400)
    def bad_request(e):
        return render_template("error_toast.html", message=str(e)), 400

    @app.errorhandler(404)
    def not_found(e):
        return render_template("error_toast.html", message="Not found"), 404

    @app.errorhandler(500)
    def server_error(e):
        return render_template("error_toast.html", message="Server error"), 500

    return app


def _empty_to_none(v: str | None) -> str | None:
    if v is None:
        return None
    v2 = v.strip()
    return v2 if v2 else None


def _parse_int(v: str | None, *, default: int, min_: int | None = None) -> int:
    try:
        n = int(str(v).strip())
    except Exception:
        return default
    if min_ is not None and n < min_:
        return min_
    return n


def _outstanding_for_item(s: Session, item_id: int) -> int:
    stmt = (
        select(
            func.coalesce(
                func.sum(
                    case(
                        (Transaction.action == "checkout", Transaction.qty),
                        (Transaction.action == "return", -Transaction.qty),
                        else_=0,
                    )
                ),
                0,
            )
        )
        .where(Transaction.item_id == item_id)
        .where(Transaction.person_id.is_not(None))
    )
    return int(s.execute(stmt).scalar_one())


def _outstanding_for_person_item(s: Session, person_id: int, item_id: int) -> int:
    stmt = (
        select(
            func.coalesce(
                func.sum(
                    case(
                        (Transaction.action == "checkout", Transaction.qty),
                        (Transaction.action == "return", -Transaction.qty),
                        else_=0,
                    )
                ),
                0,
            )
        )
        .where(Transaction.item_id == item_id)
        .where(Transaction.person_id == person_id)
    )
    return int(s.execute(stmt).scalar_one())


def _assignments_snapshot(s: Session) -> list[dict]:
    # rows: person, item, qty_held
    stmt = (
        select(
            Person.id,
            Person.full_name,
            Item.id,
            Item.name,
            Item.asset_tag,
            Item.serial_number,
            func.coalesce(
                func.sum(
                    case(
                        (Transaction.action == "checkout", Transaction.qty),
                        (Transaction.action == "return", -Transaction.qty),
                        else_=0,
                    )
                ),
                0,
            ).label("qty_held"),
        )
        .select_from(Transaction)
        .join(Person, Transaction.person_id == Person.id)
        .join(Item, Transaction.item_id == Item.id)
        .group_by(Person.id, Item.id)
        .having(func.coalesce(func.sum(case((Transaction.action == "checkout", Transaction.qty), (Transaction.action == "return", -Transaction.qty), else_=0)), 0) > 0)
        .order_by(Person.full_name.asc(), Item.name.asc())
    )
    out: list[dict] = []
    for person_id, full_name, item_id, item_name, asset_tag, serial_number, qty_held in s.execute(stmt).all():
        out.append(
            {
                "person_id": person_id,
                "full_name": full_name,
                "item_id": item_id,
                "item_name": item_name,
                "asset_tag": asset_tag,
                "serial_number": serial_number,
                "qty_held": int(qty_held),
            }
        )
    return out


def _inventory_snapshot(s: Session) -> list[dict]:
    items_list = list(s.scalars(select(Item).where(Item.status == "active")).all())
    out: list[dict] = []
    for it in items_list:
        checked_out = _outstanding_for_item(s, it.id)
        out.append(
            {
                "item_id": it.id,
                "name": it.name,
                "asset_tag": it.asset_tag,
                "location": it.location,
                "min_stock": it.min_stock,
                "on_hand": it.quantity_on_hand,
                "checked_out": checked_out,
                "available": it.quantity_on_hand - checked_out,
            }
        )
    out.sort(key=lambda r: (r["available"] - r["min_stock"], r["name"]))
    return out


if __name__ == "__main__":
    app = create_app()
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="127.0.0.1", port=port, debug=True)
