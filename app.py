import os, uuid
from datetime import date
import streamlit as st
import core

st.set_page_config(page_title="Policy Enquiry Assistant", page_icon="🛡️")
st.title("🛡️ Insurance Policy Enquiry")

S = st.session_state
S.setdefault("sid", uuid.uuid4().hex[:8])
S.setdefault("stage", "verify")      # verify -> pick -> menu
S.setdefault("matches", [])
S.setdefault("rec", None)
S.setdefault("chat", [])
S.setdefault("fails", 0)
S.setdefault("file", None)
MIME = {"pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def reset():
    for k in ("stage", "matches", "rec", "chat", "file"):
        S.pop(k, None)
    S.stage, S.matches, S.rec, S.chat, S.file = "verify", [], None, [], None


# ---------------- sidebar (admin sync) ----------------
with st.sidebar:
    if S.stage != "verify" and st.button("Start over / log out"):
        core.audit(S.sid, "LOGOUT")
        reset(); st.rerun()
    with st.expander("Admin"):
        pw = st.text_input("Admin password", type="password")
        if pw and pw == os.getenv("ADMIN_PASSWORD"):
            if st.button("Sync policies from source"):
                with st.status("Syncing...") as s:
                    n = core.ingest(progress=st.write)
                    s.update(label=f"Done ({n} updated)", state="complete")
                core.audit(S.sid, "ADMIN_SYNC", detail=f"{n} files")
        elif pw:
            st.error("Wrong password")

# ---------------- stage 1: verification ----------------
if S.stage == "verify":
    st.write("Please verify your identity to continue.")
    with st.form("verify"):
        name = st.text_input("Full name (as on policy)")
        dob = st.date_input("Date of birth", value=date(1990, 1, 1),
                            min_value=date(1900, 1, 1), max_value=date.today(), format="DD/MM/YYYY")
        factor = st.radio("Third verification factor", ["Policy number", "Registered mobile (last 4 digits)"])
        value = st.text_input("Policy number / last 4 digits", type="password")
        go = st.form_submit_button("Verify")
    if go:
        if not name.strip() or not value.strip():
            st.warning("Please fill in all fields.")
        else:
            left = core.lock_remaining(name, dob.isoformat())
            if left > 0 or S.fails >= core.MAX_ATTEMPTS:
                core.audit(S.sid, "LOCKED_OUT")
                st.error(f"Too many failed attempts. Try again in about {max(left // 60, 1)} minute(s).")
            else:
                f = "policy_no" if factor == "Policy number" else "mobile4"
                m = core.verify(name, dob.isoformat(), f, value)
                if m:
                    S.fails, S.matches = 0, m
                    S.stage = "menu" if len(m) == 1 else "pick"
                    S.rec = m[0] if len(m) == 1 else None
                    core.audit(S.sid, "VERIFY_OK", m[0]["policy_no"], f"{len(m)} policy(ies)")
                    st.rerun()
                else:
                    S.fails += 1
                    core.audit(S.sid, "VERIFY_FAIL", detail=f"attempt {S.fails}")
                    st.error(f"Details did not match our records. Attempts left: {max(core.MAX_ATTEMPTS - S.fails, 0)}")

# ---------------- stage 2: pick policy ----------------
elif S.stage == "pick":
    st.success("Verified. Multiple policies found - please choose one.")
    labels = [f"{r['plan']} - {core.mask_policy(r['policy_no'])} ({core.status_of(r)})" for r in S.matches]
    i = st.radio("Your policies", range(len(labels)), format_func=lambda x: labels[x])
    if st.button("Continue"):
        S.rec, S.stage = S.matches[i], "menu"
        core.audit(S.sid, "POLICY_SELECTED", S.rec["policy_no"])
        st.rerun()

# ---------------- stage 3: menu ----------------
else:
    r = S.rec
    st.success(f"Verified: {r['holder']} | {r['plan']} | {core.mask_policy(r['policy_no'])}")
    if len(S.matches) > 1 and st.button("Choose another policy"):
        S.stage, S.chat, S.file = "pick", [], None
        st.rerun()
    c1, c2, c3 = st.columns(3)
    if c1.button("1. Download policy file"):
        try:
            S.file = core.policy_file(r)
        except Exception as e:
            core.log.error("download failed: %s", e)
            st.error("Could not fetch the file right now.")
    if c2.button("2. Term / expiry date"):
        core.audit(S.sid, "VIEW_TERM", r["policy_no"])
        S.chat.append({"role": "assistant", "content": core.term_text(r)})
    if c3.button("3. Premium details"):
        core.audit(S.sid, "VIEW_PREMIUM", r["policy_no"])
        S.chat.append({"role": "assistant", "content": core.premium_text(r)})
    if S.file:
        data, kind, fname = S.file
        st.download_button("Download " + fname, data=data, file_name=fname, mime=MIME[kind],
                           on_click=lambda: core.audit(S.sid, "DOWNLOAD", r["policy_no"], fname))

    for m in S.chat:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
    if q := st.chat_input("Ask anything about your policy (cover, exclusions, claims...)"):
        S.chat.append({"role": "user", "content": q})
        hist = [(m["role"] if m["role"] == "user" else "assistant", m["content"]) for m in S.chat[:-1]]
        with st.spinner("Reading your policy..."):
            try:
                a = core.answer_question(r, q, hist)
            except Exception as e:
                core.log.error("rag failed: %s", e)
                a = "Sorry, I could not answer that right now."
        core.audit(S.sid, "QUESTION", r["policy_no"])
        S.chat.append({"role": "assistant", "content": a})
        st.rerun()
