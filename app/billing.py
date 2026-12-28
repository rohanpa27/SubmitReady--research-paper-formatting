"""Stripe subscriptions. Stripe hosts the card form; we never see card details."""
from __future__ import annotations

import json

import stripe

from . import config, db


def checkout_url(user, annual: bool = False) -> str:
    stripe.api_key = config.STRIPE_SECRET_KEY
    kwargs = {"customer": user["stripe_customer"]} if user["stripe_customer"] else {"customer_email": user["email"]}
    session = stripe.checkout.Session.create(
        mode="subscription", line_items=[{"price": config.STRIPE_PRICE_ID_ANNUAL if annual and config.STRIPE_PRICE_ID_ANNUAL else config.STRIPE_PRICE_ID, "quantity": 1}],
        client_reference_id=str(user["id"]), success_url=f"{config.BASE_URL}/account?upgraded=1",
        cancel_url=f"{config.BASE_URL}/pricing", **kwargs)
    return session.url


def portal_url(user) -> str:
    stripe.api_key = config.STRIPE_SECRET_KEY
    return stripe.billing_portal.Session.create(customer=user["stripe_customer"],
                                                return_url=f"{config.BASE_URL}/account").url


def subscription_status(customer: str) -> str:
    """Ask Stripe for the current state so that late or out-of-order events cannot mislead us."""
    stripe.api_key = config.STRIPE_SECRET_KEY
    subscriptions = stripe.Subscription.list(customer=customer, status="all", limit=10)
    active = any(s["status"] in ("active", "trialing", "past_due") for s in subscriptions["data"])
    return "pro" if active else "free"


def handle_webhook(payload: bytes, signature: str) -> None:
    stripe.Webhook.construct_event(payload, signature, config.STRIPE_WEBHOOK_SECRET)  # raises if forged
    event = json.loads(payload)
    obj = event["data"]["object"]
    customer = obj.get("customer")
    if event["type"] == "checkout.session.completed" and obj.get("client_reference_id") and customer:
        db.run("UPDATE users SET stripe_customer=? WHERE id=?", customer, int(obj["client_reference_id"]))
    elif not event["type"].startswith("customer.subscription."):
        return
    if customer:
        db.run("UPDATE users SET plan=? WHERE stripe_customer=?", subscription_status(customer), customer)
