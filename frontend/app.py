"""Asset Desk - Streamlit front end. Talks to the FastAPI service over HTTP only."""
from __future__ import annotations

import os

import pandas as pd
import streamlit as st

import api_client
from helpers import CONFIDENCE_BADGE, EDIT_FIELDS, ISSUE_LABELS, SORT_FIELDS, STATUS_LABEL, changed_fields

st.set_page_config(page_title="Asset Desk", page_icon="🗂️", layout="wide")


def client() -> api_client.ApiClient:
    return api_client.ApiClient(os.getenv("API_URL", api_client.DEFAULT_URL))


def flash(kind: str, msg: str) -> None:
    st.session_state.setdefault("flash", []).append((kind, msg))


def show_flash() -> None:
    for kind, msg in st.session_state.pop("flash", []):
        {"success": st.success, "error": st.error, "warning": st.warning}.get(kind, st.info)(msg)


def call(fn, *args, spinner: str = "Loading…", **kwargs):
    """Run an API call with a spinner; on failure show the error and return None."""
    try:
        with st.spinner(spinner):
            return fn(*args, **kwargs)
    except api_client.ApiError as e:
        st.error(f"{e}")
        return None


@st.cache_data(ttl=60, show_spinner=False)
def _meta(url: str):
    return api_client.ApiClient(url).meta()


def meta() -> dict | None:
    try:
        return _meta(os.getenv("API_URL", api_client.DEFAULT_URL))
    except api_client.ApiError as e:
        st.error(f"{e}")
        return None


# ------------------------------------------------------------------ dashboard
def page_dashboard() -> None:
    st.header("Dashboard")
    api = client()
    summary = call(api.summary, spinner="Loading summary…")
    report = call(api.report, spinner="Checking data quality…")
    if summary is None:
        st.info("The dashboard needs the API. Check the connection and refresh.")
        return
    open_n = call(api.suggestions, status="open", page_size=1)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Devices", summary["total_devices"])
    c2.metric("Issues detected", report["total_issues"] if report else "–")
    c3.metric("Devices with issues", report["devices_affected"] if report else "–")
    c4.metric("Suggestions awaiting review", open_n["total"] if open_n else "–")
    if summary["total_devices"] == 0:
        st.warning("No devices loaded. Check that the CSV import ran.")
        return

    left, mid, right = st.columns(3)
    for col, title, key in ((left, "By status", "by_status"), (mid, "By country", "by_country"),
                            (right, "By device type", "by_device_type")):
        with col:
            st.subheader(title)
            st.bar_chart(pd.Series(summary[key], name="devices"), horizontal=True)
    st.caption(summary["note"])

    st.subheader("Data-quality issues")
    if report and report["by_type"]:
        df = pd.DataFrame({"Issue": [ISSUE_LABELS.get(k, k) for k in report["by_type"]],
                           "Records": list(report["by_type"].values())})
        st.dataframe(df, hide_index=True, width="stretch")
        st.caption("Go to **AI review** to generate suggestions. Nothing is changed until you approve it.")
    elif report:
        st.success("No data-quality issues detected.")


# -------------------------------------------------------------------- devices
def _reset_page() -> None:
    st.session_state["dev_page"] = 1


def page_devices() -> None:
    st.header("Devices")
    show_flash()
    api = client()
    opts = call(api.filters, spinner="Loading filters…") or {"countries": [], "statuses": [], "device_types": []}
    ss = st.session_state
    ss.setdefault("dev_page", 1)

    f1, f2, f3, f4 = st.columns([3, 2, 2, 2])
    q = f1.text_input("Search", placeholder="tag, serial, model, person, country…", key="f_q", on_change=_reset_page)
    country = f2.selectbox("Country", ["All", *opts["countries"]], key="f_country", on_change=_reset_page)
    status = f3.selectbox("Status", ["All", *opts["statuses"]], key="f_status", on_change=_reset_page)
    dtype = f4.selectbox("Type", ["All", *opts["device_types"]], key="f_type", on_change=_reset_page)
    s1, s2, s3 = st.columns([2, 1, 1])
    sort = s1.selectbox("Sort by", SORT_FIELDS, key="f_sort", on_change=_reset_page)
    order = s2.radio("Order", ["asc", "desc"], horizontal=True, key="f_order", on_change=_reset_page)
    page_size = s3.selectbox("Rows per page", [10, 25, 50, 100], index=1, key="f_size", on_change=_reset_page)

    data = call(api.devices, q=q, country=country, status=status, device_type=dtype, sort=sort,
                order=order, page=ss["dev_page"], page_size=page_size, spinner="Loading devices…")
    if data is None:
        return
    if ss["dev_page"] > data["pages"]:
        ss["dev_page"] = data["pages"]
        st.rerun()
    st.caption(f"{data['total']} device(s) · page {data['page']} of {data['pages']}")
    if not data["items"]:
        st.info("No devices match these filters. Try clearing the search or a filter.")
        return

    df = pd.DataFrame(data["items"])
    shown = ["asset_tag", "serial_number", "device_type", "manufacturer", "model", "status", "assigned_to",
             "country", "purchase_date", "warranty_end", "cost"]
    ev = st.dataframe(df[shown], hide_index=True, width="stretch", on_select="rerun",
                      selection_mode="single-row", key=f"dev_table_{ss['dev_page']}")
    p1, p2, p3 = st.columns([1, 1, 6])
    if p1.button("◀ Prev", disabled=ss["dev_page"] <= 1):
        ss["dev_page"] -= 1
        st.rerun()
    if p2.button("Next ▶", disabled=ss["dev_page"] >= data["pages"]):
        ss["dev_page"] += 1
        st.rerun()

    rows = ev.selection.rows if ev and ev.selection else []
    if not rows:
        st.info("Select a row to view and edit the device.")
        return
    device_detail(api, data["items"][rows[0]])


def device_detail(api: api_client.ApiClient, device: dict) -> None:
    m = meta()
    if m is None:
        return
    st.subheader(f"Edit {device['asset_tag']}")
    st.caption("Showing the stored values. Free-text spellings such as 'DE' are accepted and saved as the standard name.")

    def options(current, canon):
        return [current, *canon] if current and current not in canon else list(canon)

    with st.form(f"edit_{device['id']}"):
        a, b, c = st.columns(3)
        v = {}
        v["asset_tag"] = a.text_input("Asset tag", device["asset_tag"])
        v["serial_number"] = b.text_input("Serial number", device["serial_number"] or "")
        v["model"] = c.text_input("Model", device["model"] or "")
        opts_type = options(device["device_type"], m["device_types"])
        v["device_type"] = a.selectbox("Device type", opts_type, index=opts_type.index(device["device_type"]) if device["device_type"] in opts_type else 0)
        opts_m = options(device["manufacturer"], m["manufacturers"])
        v["manufacturer"] = b.selectbox("Manufacturer", opts_m, index=opts_m.index(device["manufacturer"]) if device["manufacturer"] in opts_m else 0)
        opts_s = options(device["status"], m["statuses"])
        v["status"] = c.selectbox("Status", opts_s, index=opts_s.index(device["status"]) if device["status"] in opts_s else 0)
        v["assigned_to"] = a.text_input("Assigned to", device["assigned_to"] or "")
        opts_c = options(device["country"], m["countries"])
        v["country"] = b.selectbox("Country", opts_c, index=opts_c.index(device["country"]) if device["country"] in opts_c else 0)
        v["cost"] = c.text_input("Cost", "" if device["cost"] is None else str(device["cost"]))
        v["purchase_date"] = a.text_input("Purchase date (YYYY-MM-DD)", device["purchase_date"] or "")
        v["warranty_end"] = b.text_input("Warranty end (YYYY-MM-DD)", device["warranty_end"] or "")
        submitted = st.form_submit_button("Save changes", type="primary")

    if submitted:
        try:
            changes = changed_fields(device, {k: v[k] for k in EDIT_FIELDS})
        except ValueError:
            st.error("Cost must be a number.")
            return
        if not changes:
            st.info("Nothing changed.")
        else:
            try:
                with st.spinner("Saving…"):
                    api.update_device(device["id"], changes)
                flash("success", f"Saved {device['asset_tag']}: {', '.join(changes)}")
                st.rerun()
            except api_client.ApiError as e:
                if e.errors:
                    for field, msg in e.errors.items():
                        st.error(f"**{field}**: {msg}")
                else:
                    st.error(str(e))

    with st.expander("Change history"):
        hist = call(api.history, device["id"])
        if hist:
            st.dataframe(pd.DataFrame(hist)[["changed_at", "field", "old_value", "new_value", "source"]],
                         hide_index=True, width="stretch")
        elif hist is not None:
            st.caption("No changes recorded for this device.")


# ------------------------------------------------------------------ AI review
def page_review() -> None:
    st.header("AI data-quality review")
    show_flash()
    api = client()
    report = call(api.report, spinner="Checking data quality…")
    if report is None:
        return
    st.caption(f"AI provider: **{report['ai_provider']}** "
               f"{'(offline mock mode — no API key needed)' if report['ai_provider'] == 'mock' else ''} · "
               f"{report['total_issues']} issue(s) currently detected on {report['devices_affected']} device(s). "
               "Suggestions never change a record until you approve them.")

    if st.button("🔍 Scan & generate suggestions", type="primary"):
        res = call(api.scan, spinner="Scanning records and asking the AI for suggestions…")
        if res:
            msg = (f"Scan finished: {res['suggestions_created']} new suggestion(s), {res['already_known']} already known, "
                   f"{res['superseded']} no longer applicable.")
            flash("warning" if res["ai_failures"] else "success",
                  msg + (f" {res['ai_failures']} could not get an AI suggestion and need manual review (rescan to retry)."
                         if res["ai_failures"] else ""))
            st.session_state["rev_page"] = 1
            st.rerun()

    ss = st.session_state
    ss.setdefault("rev_page", 1)
    c1, c2, c3 = st.columns([2, 3, 1])
    status = c1.selectbox("Show", ["open", "pending", "needs_review", "approved", "rejected", "superseded", "all"],
                          format_func=lambda s: {"open": "Open (needs a decision)", "all": "All"}.get(s, STATUS_LABEL.get(s, s)),
                          key="rev_status", on_change=lambda: ss.update(rev_page=1))
    itype = c2.selectbox("Issue type", ["All", *ISSUE_LABELS], format_func=lambda t: ISSUE_LABELS.get(t, t),
                         key="rev_type", on_change=lambda: ss.update(rev_page=1))
    size = c3.selectbox("Per page", [10, 20, 50], key="rev_size", on_change=lambda: ss.update(rev_page=1))

    data = call(api.suggestions, status=status, issue_type=itype, page=ss["rev_page"], page_size=size,
                spinner="Loading suggestions…")
    if data is None:
        return
    if ss["rev_page"] > data["pages"]:
        ss["rev_page"] = data["pages"]
        st.rerun()
    if not data["items"]:
        st.info("Nothing here. Run a scan to generate suggestions, or change the filters." if status in {"open", "all"}
                else "No suggestions with this status.")
        return
    st.caption(f"{data['total']} suggestion(s) · page {data['page']} of {data['pages']}")
    for s in data["items"]:
        suggestion_card(api, s)
    p1, p2, _ = st.columns([1, 1, 6])
    if p1.button("◀ Prev", key="rev_prev", disabled=ss["rev_page"] <= 1):
        ss["rev_page"] -= 1
        st.rerun()
    if p2.button("Next ▶", key="rev_next", disabled=ss["rev_page"] >= data["pages"]):
        ss["rev_page"] += 1
        st.rerun()


def suggestion_card(api: api_client.ApiClient, s: dict) -> None:
    sid = s["id"]
    with st.container(border=True):
        top, right = st.columns([5, 2])
        top.markdown(f"**{s['asset_tag']}** · {ISSUE_LABELS.get(s['issue_type'], s['issue_type'])} "
                     f"· field `{s['field']}`")
        right.markdown(f"{STATUS_LABEL.get(s['status'], s['status'])} · confidence {CONFIDENCE_BADGE[s['confidence']]}")
        cur = s["current_value"] if s["current_value"] is not None else "∅ (empty)"
        if s["suggested_value"] is not None:
            st.markdown(f"`{cur}`  →  **`{s['suggested_value']}`**")
        else:
            st.markdown(f"Current value: `{cur}` — **no automatic fix proposed** (a human must decide).")
        st.write(s["reason"])
        if s.get("validation_note"):
            st.warning(s["validation_note"], icon="⚠️")
        ctx = s.get("context") or {}
        if ctx.get("also_used_by"):
            with st.expander("Other records involved"):
                st.dataframe(pd.DataFrame(ctx["also_used_by"]), hide_index=True, width="stretch")

        if s["status"] == "pending":
            a, r, _ = st.columns([1, 1, 4])
            if a.button("✅ Approve", key=f"ap_{sid}", type="primary"):
                _decide(api.approve, sid, f"Approved: {s['asset_tag']} {s['field']} → {s['suggested_value']}")
            if r.button("✖ Reject", key=f"rj_{sid}"):
                _decide(api.reject, sid, f"Rejected suggestion for {s['asset_tag']}; record unchanged.")
        elif s["status"] == "needs_review":
            val = st.text_input("Correct value (entered by you)", key=f"val_{sid}",
                                help="Checked with the same rules as a manual edit before it is saved.")
            a, r, _ = st.columns([1.3, 1, 4])
            if a.button("Apply my value", key=f"apv_{sid}", type="primary", disabled=not val.strip()):
                _decide(api.approve, sid, f"Applied your value to {s['asset_tag']} {s['field']}.", value=val)
            if r.button("✖ Dismiss", key=f"dis_{sid}"):
                _decide(api.reject, sid, f"Dismissed item for {s['asset_tag']}; record unchanged.")
        elif s["status"] == "approved":
            st.caption(f"Applied `{s['applied_value']}` at {s['decided_at']}.")
        elif s.get("decided_at"):
            st.caption(f"{STATUS_LABEL[s['status']]} at {s['decided_at']}" + (f" — {s['decision_note']}" if s.get("decision_note") else ""))


def _decide(fn, sid: int, ok_msg: str, **kwargs) -> None:
    try:
        with st.spinner("Saving decision…"):
            fn(sid, **kwargs)
        flash("success", ok_msg)
    except api_client.ApiError as e:
        flash("error", f"Could not apply: {e}")
    st.rerun()


# ----------------------------------------------------------------------- main
def main() -> None:
    st.sidebar.title("🗂️ Asset Desk")
    page = st.sidebar.radio("Navigate", ["Dashboard", "Devices", "AI review"], label_visibility="collapsed")
    st.sidebar.caption(f"API: {os.getenv('API_URL', api_client.DEFAULT_URL)}")
    {"Dashboard": page_dashboard, "Devices": page_devices, "AI review": page_review}[page]()


if __name__ == "__main__":  # Streamlit runs the script as __main__; tests can import the module
    main()
