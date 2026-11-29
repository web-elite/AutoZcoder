import { el, fill } from "../core/dom.js";
import { api } from "../core/api.js";
import { button, badge } from "../core/ui.js";
import { toast } from "../core/toast.js";
import { t } from "../core/i18n.js";

function providerCard(p, signal, reload) {
  const enabled = el("input", { type: "checkbox", checked: p.enabled });
  const model = el("input", { class: "input", value: p.model_id || "", placeholder: t("credits.model_placeholder") });
  const routeModel = el("code", { text: p.id + "::" + (p.model_id || "<model-id>") });
  model.addEventListener("input", () => { routeModel.textContent = p.id + "::" + (model.value.trim() || "<model-id>"); });
  const keys = el("textarea", { class: "input", rows: 3, placeholder: p.has_keys
    ? t("credits.keys_saved", { n: p.key_count }) : t("credits.keys_placeholder") });
  keys.autocomplete = "off";
  keys.spellcheck = false;
  const status = el("p", { class: "field__help", role: "status", text:
    p.last_check === "ok" ? t("credits.check_ok") : p.last_check === "error"
      ? t("credits.check_error", { error: p.last_error }) : t("credits.not_checked") });
  const save = button({ label: t("credits.save"), onClick: async () => {
    save.disabled = true;
    try {
      const body = { enabled: enabled.checked, model_id: model.value.trim() };
      if (keys.value.trim()) body.api_keys = keys.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
      const result = await api.put("/admin/credits/providers/" + p.id, body, { signal });
      if (result.error) throw new Error(result.error);
      keys.value = "";
      toast(t("credits.saved"), "ok");
      await reload();
    } catch (e) { if (e.name !== "AbortError") toast(e.message, "err"); }
    finally { save.disabled = false; }
  }});
  const test = button({ label: t("credits.test"), variant: "ghost", onClick: async () => {
    test.disabled = true;
    try {
      const result = await api.post("/admin/credits/providers/" + p.id + "/test", {}, { signal });
      status.textContent = result.ok ? t("credits.check_ok") : t("credits.check_error", { error: result.error });
      toast(status.textContent, result.ok ? "ok" : "warn");
    } catch (e) { if (e.name !== "AbortError") toast(e.message, "err"); }
    finally { test.disabled = false; }
  }});
  const clear = button({ label: t("credits.clear_keys"), variant: "quiet", onClick: async () => {
    if (!confirm(t("credits.clear_confirm"))) return;
    try {
      await api.put("/admin/credits/providers/" + p.id, { clear_keys: true }, { signal });
      toast(t("credits.keys_cleared"), "ok");
      await reload();
    } catch (e) { if (e.name !== "AbortError") toast(e.message, "err"); }
  }});
  return el("article", { class: "card stack", style: { padding: "16px", gap: "12px" } }, [
    el("div", { class: "row row--tight" }, [
      el("strong", { text: p.name }), badge(p.offer_status === "ongoing" ? t("credits.ongoing")
        : p.offer_status === "trial" ? t("credits.trial") : t("credits.verify"),
        p.offer_status === "ongoing" ? "ok" : "warn"),
      el("span", { class: "spacer" }),
      el("label", { class: "row row--tight" }, [enabled, el("span", { text: t("credits.enabled") })]),
    ]),
    el("p", { class: "field__help", text: p.offer }),
    el("p", { class: "field__help", text: p.notes }),
    el("p", { class: "field__help", text: t("credits.limits", { value: p.limits || "—" }) }),
    el("p", { class: "field__help", text: t("credits.eligibility", { value: p.eligibility || "—" }) }),
    el("p", { class: "field__help", text: t("credits.commercial", { value: p.commercial_use || "—" }) }),
    el("p", { class: "field__help", text: t("credits.checked", { value: p.checked_at || "—" }) }),
    el("div", { class: "row row--tight" }, [
      el("a", { href: p.signup_url, target: "_blank", rel: "noopener noreferrer", text: t("credits.signup") }),
      el("a", { href: p.docs_url, target: "_blank", rel: "noopener noreferrer", text: t("credits.docs") }),
      el("a", { href: p.claim_url, target: "_blank", rel: "noopener noreferrer", text: t("credits.claim") }),
    ]),
    el("label", { class: "field" }, [el("span", { class: "field__label", text: t("credits.model") }), model]),
    el("div", { class: "field__help" }, [t("credits.route_model") + " ", routeModel]),
    el("label", { class: "field" }, [el("span", { class: "field__label", text: t("credits.api_keys") }), keys]),
    el("p", { class: "field__help", text: t("credits.keys_help") }),
    el("div", { class: "row row--tight" }, [save, test, clear]),
    status,
  ]);
}

export async function mount({ root, signal }) {
  const heading = el("div", { class: "stack--tight" }, [
    el("h2", { text: t("credits.title") }),
    el("p", { class: "field__help", text: t("credits.description") }),
  ]);
  const list = el("div", { class: "stack" });
  const reload = async () => {
    const data = await api.get("/admin/credits/providers", { signal });
    if (signal.aborted) return;
    fill(list, (data.providers || []).map(p => providerCard(p, signal, reload)));
  };
  fill(root, el("div", { class: "stack" }, [heading, list]));
  await reload();
  return { refresh: reload };
}
