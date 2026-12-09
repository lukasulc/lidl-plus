"""Receipt and coupon command handlers for the Lidl Plus CLI."""

import json
from datetime import datetime, timezone


def save_tickets(args, login, save_refresh_token):
    """Save receipt details to disk."""
    if args["limit"] < 1:
        raise ValueError("--limit must be at least 1")

    api = login(args)
    receipt_id = args.get("receipt_id")
    if receipt_id:
        selected = [{"id": id} for id in receipt_id]
    else:
        tickets = api.tickets()
        selected = tickets if args["all"] else tickets[: args["limit"]]
    output_dir = args["output_dir"]
    output_dir.mkdir(parents=True, exist_ok=True)

    fetched_ids = []
    for i, ticket in enumerate(selected):
        receipt_path = output_dir / f"{ticket['id']}.json"
        existing_detail = json.loads(receipt_path.read_text(encoding="utf-8"))
        existing_ticket = existing_detail.get("ticket") or {}
        if receipt_path.is_file() and not args.get("replace_existing") and existing_ticket.get("htmlPrintedReceipt"):
            print(f"Skipping {ticket['id']} (already exists)")
            continue

        # Print progress every 10 receipts to avoid spamming the console
        if i % 10 == 0 and i > 0:
            print(f"Fetching receipt {i + 1}/{len(selected)}: {ticket['id']}")
        detail = api.ticket(ticket["id"])
        fetched_ids.append(ticket["id"])
        receipt_path.write_text(
            json.dumps(detail, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        receipt_html = detail["ticket"].get("htmlPrintedReceipt")
        if receipt_html:
            (output_dir / f"{ticket['id']}.html").write_text(
                receipt_html,
                encoding="utf-8",
            )

    history_path = output_dir / "run-history.json"
    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else []
    history.append(
        {
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "total_receipts": len(selected),
            "receipt_ids": [ticket["id"] for ticket in selected],
            "fetched_receipt_ids": fetched_ids,
        }
    )
    history_path.write_text(
        json.dumps(history, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    save_refresh_token(api, args)
    print(f"Saved {len(fetched_ids)} receipt(s) of {len(selected)} selected to {output_dir}")


def parse_api_datetime(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def available_coupon(coupon, now):
    if coupon.get("isActivated"):
        return False
    validity = coupon.get("validity", {})
    starts_at = validity.get("start")
    ends_at = validity.get("end")
    return (not starts_at or parse_api_datetime(starts_at) <= now) and (
        not ends_at or parse_api_datetime(ends_at) >= now
    )


def activate_coupons(args, login, save_refresh_token):
    """List coupons or activate all currently available coupons."""
    api = login(args)
    coupons = api.coupons()
    if not args["all"]:
        print(json.dumps(coupons, ensure_ascii=False, indent=2))
        save_refresh_token(api, args)
        return

    activated = 0
    now = datetime.now(timezone.utc)
    for section in coupons.get("sections", []):
        for coupon in section.get("promotions", []):
            if available_coupon(coupon, now):
                api.activate_coupon(coupon["id"])
                activated += 1

    save_refresh_token(api, args)
    print(f"Activated {activated} coupon(s)")
