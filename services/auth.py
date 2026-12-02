from __future__ import annotations

import hmac
import os

import streamlit as st


def require_access() -> None:
    """Optional shared-password gate; mandatory in the hosted Render deployment."""
    cloud_mode = os.getenv("STOCKPILOT_CLOUD_MODE", "false").strip().lower() == "true"
    expected = os.getenv("STOCKPILOT_ACCESS_PASSWORD", "")

    if cloud_mode and not expected:
        st.error(
            "StockPilot cloud setup is incomplete. Set STOCKPILOT_ACCESS_PASSWORD "
            "in your hosting provider's environment variables, then redeploy."
        )
        st.stop()

    # Local installations remain frictionless unless a password is explicitly configured.
    if not expected:
        return

    if st.session_state.get("stockpilot_authenticated") is True:
        with st.sidebar:
            st.caption("Shared workspace · signed in")
            if st.button("Log out", key="stockpilot_logout", use_container_width=True):
                st.session_state.pop("stockpilot_authenticated", None)
                st.rerun()
        return

    st.title("📦 StockPilot")
    st.subheader("Sign in to the shared inventory workspace")
    st.caption("Enter the workspace access password provided by the workspace owner.")
    with st.form("stockpilot_login_form"):
        supplied = st.text_input("Workspace password", type="password")
        submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
    if submitted:
        if hmac.compare_digest(supplied, expected):
            st.session_state.stockpilot_authenticated = True
            st.rerun()
        st.error("That password was not accepted. Try again or contact the workspace owner.")
    st.stop()
