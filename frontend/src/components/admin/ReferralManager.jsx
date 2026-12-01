import { useCallback, useEffect, useState } from "react"
import { ChevronLeft, ChevronRight, Gift, LoaderCircle, Search, X } from "lucide-react"
import API from "../../api/api"
import { formatRupees, formatShortDate } from "../../utils/referral"
import { StatusChip } from "../referral/ReferralParts"

function ModalShell({ title, onClose, busy, children }) {
  return <div className="fixed inset-0 z-[100] grid place-items-center bg-black/70 p-4"><div className="w-full max-w-xl rounded-2xl border border-white/15 bg-[#151515] p-5 shadow-2xl"><div className="mb-4 flex items-center justify-between gap-4"><h2 className="text-lg font-bold text-white">{title}</h2><button type="button" disabled={busy} onClick={onClose} className="rounded-lg p-2 text-white/60 hover:bg-white/10"><X className="h-5 w-5" /></button></div>{children}</div></div>
}

const STATUS_TABS = [
  { id: "all", label: "All" },
  { id: "pending", label: "Pending" },
  { id: "eligible", label: "Eligible" },
  { id: "rewarded", label: "Rewarded" },
  { id: "rejected", label: "Rejected" },
  { id: "reversed", label: "Reversed" },
]

const ACTIONS_BY_STATUS = {
  pending: [{ action: "credit", label: "Credit reward" }, { action: "reject", label: "Reject" }],
  eligible: [{ action: "credit", label: "Credit reward" }, { action: "reject", label: "Reject" }],
  rejected: [{ action: "credit", label: "Credit reward" }],
  rewarded: [{ action: "reverse", label: "Reverse reward" }],
  reversed: [],
}

const ACTION_COPY = {
  credit: { title: "Credit this reward?", button: "Credit reward", tone: "bg-green-500 hover:bg-green-400", hint: "The current reward amount is added to the referrer's wallet as a new ledger entry." },
  reject: { title: "Reject this referral?", button: "Reject referral", tone: "bg-red-500 hover:bg-red-400", hint: "No reward will be paid for this referral." },
  reverse: { title: "Reverse this reward?", button: "Reverse reward", tone: "bg-orange-500 hover:bg-orange-400", hint: "A debit entry is added to the referrer's wallet. The original credit stays in the history." },
}

const getErrorMessage = (error, fallback) => {
  const status = error?.response?.status
  const detail = error?.response?.data?.detail
  if (status && status < 500 && typeof detail === "string") return detail
  if (!error?.response) return "Can't reach the server. Check your connection and try again."
  return fallback
}

const toForm = (config) => ({
  enabled: config.enabled,
  reward_amount: String(config.reward_amount ?? ""),
  min_order_amount: String(config.min_order_amount ?? 0),
  max_reward_per_user: String(config.max_reward_per_user ?? 0),
  eligible_status: config.eligible_status,
  wallet_enabled: config.wallet_enabled,
  wallet_only_orders: config.wallet_only_orders,
  link_base_url: config.link_base_url || "",
  description: config.description || "",
})

function Toggle({ label, hint, checked, onChange }) {
  return (
    <label className="flex cursor-pointer items-start justify-between gap-4 rounded-xl border border-white/10 bg-black/20 p-3">
      <span className="min-w-0">
        <span className="block text-sm font-semibold text-white">{label}</span>
        {hint && <span className="mt-0.5 block text-xs text-white/45">{hint}</span>}
      </span>
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="mt-1 h-5 w-5 shrink-0 accent-yellow-400"
      />
    </label>
  )
}

function NumberField({ label, hint, value, onChange }) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-semibold text-white">{label}</span>
      <div className="relative">
        <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-white/40">₹</span>
        <input
          type="number"
          min="0"
          step="0.01"
          inputMode="decimal"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 py-2 pl-7 pr-3 text-white outline-none focus:border-yellow-400/60"
        />
      </div>
      {hint && <span className="mt-1 block text-xs text-white/40">{hint}</span>}
    </label>
  )
}

function ReviewDialog({ referral, action, onClose, onDone }) {
  const [reason, setReason] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const copy = ACTION_COPY[action]
  const ready = reason.trim().length >= 3

  const submit = async () => {
    if (!ready || busy) return
    setBusy(true)
    setError("")
    try {
      await API.post(`/admin/referrals/${referral.id}/review`, { action, reason: reason.trim() })
      onDone()
    } catch (requestError) {
      setError(getErrorMessage(requestError, "Unable to update this referral."))
      setBusy(false)
    }
  }

  return (
    <ModalShell title={copy.title} onClose={onClose} busy={busy}>
      <div className="space-y-4">
        <div className="rounded-2xl border border-white/10 bg-black/30 p-4 text-sm text-white/75">
          <p><span className="text-white/40">Referrer</span> {referral.referrer.username} ({referral.referrer.code})</p>
          <p className="mt-1"><span className="text-white/40">Referred</span> {referral.referred.username}</p>
          <p className="mt-1"><span className="text-white/40">Status</span> {referral.status_label}</p>
          {referral.review_note && <p className="mt-1"><span className="text-white/40">Note</span> {referral.review_note}</p>}
        </div>
        <p className="text-sm text-white/55">{copy.hint}</p>
        <label className="block">
          <span className="mb-1.5 block text-sm text-white/60">Reason <span className="text-red-300">(required, kept in the audit trail)</span></span>
          <textarea
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={300}
            rows={3}
            className="w-full rounded-xl border border-white/10 bg-black/30 p-3 text-white outline-none focus:border-yellow-400/60"
          />
        </label>
        {error && <p role="alert" className="rounded-xl border border-red-400/30 bg-red-500/10 px-3 py-2 text-sm text-red-200">{error}</p>}
        <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
          <button type="button" onClick={onClose} disabled={busy} className="min-h-11 rounded-xl border border-white/10 bg-white/5 px-5 font-semibold text-white disabled:opacity-50">Cancel</button>
          <button
            type="button"
            onClick={submit}
            disabled={!ready || busy}
            className={`inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-5 font-bold text-black disabled:opacity-50 ${copy.tone}`}
          >
            {busy && <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />}
            {copy.button}
          </button>
        </div>
      </div>
    </ModalShell>
  )
}

function ReferralManager() {
  const [form, setForm] = useState(null)
  const [saving, setSaving] = useState(false)
  const [saveMessage, setSaveMessage] = useState({ kind: "", text: "" })
  const [statusFilter, setStatusFilter] = useState("all")
  const [draftSearch, setDraftSearch] = useState("")
  const [search, setSearch] = useState("")
  const [page, setPage] = useState(1)
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState("")
  const [dialog, setDialog] = useState(null)

  const loadList = useCallback(async () => {
    try {
      const params = { status: statusFilter, page, page_size: 20 }
      if (search) params.q = search
      const response = await API.get("/admin/referrals", { params, cache: false })
      setData(response.data)
      setLoadError("")
    } catch (error) {
      setLoadError(getErrorMessage(error, "Unable to load referrals."))
    } finally {
      setLoading(false)
    }
  }, [statusFilter, page, search])

  useEffect(() => {
    loadList()
  }, [loadList])

  useEffect(() => {
    let cancelled = false
    API.get("/admin/referral-config", { cache: false })
      .then((response) => { if (!cancelled) setForm(toForm(response.data)) })
      .catch((error) => { if (!cancelled) setSaveMessage({ kind: "error", text: getErrorMessage(error, "Unable to load the referral settings.") }) })
    return () => { cancelled = true }
  }, [])

  const update = (field, value) => {
    setForm((current) => ({ ...current, [field]: value }))
    setSaveMessage({ kind: "", text: "" })
  }

  const save = async (event) => {
    event.preventDefault()
    if (saving) return
    const toNumber = (value) => Number(value === "" ? 0 : value)
    const payload = {
      enabled: form.enabled,
      reward_amount: toNumber(form.reward_amount),
      min_order_amount: toNumber(form.min_order_amount),
      max_reward_per_user: toNumber(form.max_reward_per_user),
      eligible_status: form.eligible_status,
      wallet_enabled: form.wallet_enabled,
      wallet_only_orders: form.wallet_only_orders,
      link_base_url: form.link_base_url.trim() || null,
      description: form.description.trim() || null,
    }
    if ([payload.reward_amount, payload.min_order_amount, payload.max_reward_per_user].some((value) => !Number.isFinite(value) || value < 0)) {
      setSaveMessage({ kind: "error", text: "Enter valid amounts (0 or more)." })
      return
    }
    if (payload.reward_amount > 100000 || payload.min_order_amount > 1000000 || payload.max_reward_per_user > 10000000) {
      setSaveMessage({ kind: "error", text: "One of the amounts is too large. The reward can be at most ₹1,00,000." })
      return
    }
    setSaving(true)
    try {
      const response = await API.put("/admin/referral-config", payload)
      setForm(toForm(response.data))
      setSaveMessage({ kind: "success", text: "Saved. New rewards use these settings; rewards already credited keep their amount." })
    } catch (error) {
      setSaveMessage({ kind: "error", text: getErrorMessage(error, "Unable to save the referral settings.") })
    } finally {
      setSaving(false)
    }
  }

  const submitSearch = (event) => {
    event.preventDefault()
    setSearch(draftSearch.trim())
    setPage(1)
  }

  const counts = data?.counts || {}

  return (
    <div className="space-y-6">
      <div>
        <div className="mb-1 flex items-center gap-2 text-yellow-400">
          <Gift className="h-5 w-5" aria-hidden="true" />
          <span className="text-xs font-bold uppercase tracking-widest">Refer &amp; Earn</span>
        </div>
        <h2 className="text-lg font-black text-white sm:text-2xl">Referral programme</h2>
      </div>

      {/* Configuration */}
      <form onSubmit={save} className="space-y-4 rounded-3xl border border-white/10 bg-white/5 p-4 sm:p-5">
        {!form ? (
          <div className="h-40 animate-pulse rounded-2xl bg-white/5" />
        ) : (
          <>
            <Toggle
              label="Referral programme"
              hint="When off, no new referrals are attributed and no rewards are credited."
              checked={form.enabled}
              onChange={(value) => update("enabled", value)}
            />
            <div className="grid gap-4 sm:grid-cols-3">
              <NumberField label="Reward per successful referral" value={form.reward_amount} onChange={(value) => update("reward_amount", value)} />
              <NumberField label="Minimum order value" hint="0 = any order" value={form.min_order_amount} onChange={(value) => update("min_order_amount", value)} />
              <NumberField label="Maximum reward per user" hint="0 = no limit" value={form.max_reward_per_user} onChange={(value) => update("max_reward_per_user", value)} />
            </div>
            <label className="block">
              <span className="mb-1 block text-sm font-semibold text-white">Reward is credited when</span>
              <select
                value={form.eligible_status}
                onChange={(event) => update("eligible_status", event.target.value)}
                className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 px-3 text-white outline-none focus:border-yellow-400/60"
              >
                <option value="approved" className="bg-black">the referred user's payment is approved by an admin</option>
                <option value="delivered" className="bg-black">the referred user's order is delivered</option>
              </select>
            </label>
            <div className="grid gap-3 sm:grid-cols-2">
              <Toggle
                label="Referral balance can pay for orders"
                hint="Customers can apply their available balance at checkout."
                checked={form.wallet_enabled}
                onChange={(value) => update("wallet_enabled", value)}
              />
              <Toggle
                label="Allow wallet-only (₹0) orders"
                hint="Off: some amount must always be paid by UPI."
                checked={form.wallet_only_orders}
                onChange={(value) => update("wallet_only_orders", value)}
              />
            </div>
            <label className="block">
              <span className="mb-1 block text-sm font-semibold text-white">Referral link domain <span className="font-normal text-white/40">(optional)</span></span>
              <input
                value={form.link_base_url}
                onChange={(event) => update("link_base_url", event.target.value)}
                placeholder="https://your-domain.com"
                className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 px-3 text-white outline-none focus:border-yellow-400/60"
              />
              <span className="mt-1 block text-xs text-white/40">Leave empty to use the site's configured domain. Links look like https://domain/refer/CODE.</span>
            </label>
            <label className="block">
              <span className="mb-1 block text-sm font-semibold text-white">Programme description shown to customers</span>
              <textarea
                value={form.description}
                onChange={(event) => update("description", event.target.value)}
                maxLength={500}
                rows={3}
                placeholder="Invite friends. Earn rewards on successful orders."
                className="w-full rounded-xl border border-white/10 bg-black/30 p-3 text-white outline-none focus:border-yellow-400/60"
              />
            </label>
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
              <button
                type="submit"
                disabled={saving}
                className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-yellow-400 px-6 font-bold text-black transition hover:bg-yellow-300 disabled:opacity-60"
              >
                {saving && <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />}
                Save settings
              </button>
              {saveMessage.text && (
                <p role={saveMessage.kind === "error" ? "alert" : "status"} className={`text-sm ${saveMessage.kind === "error" ? "text-red-300" : "text-emerald-300"}`}>
                  {saveMessage.text}
                </p>
              )}
            </div>
          </>
        )}
        {!form && saveMessage.text && <p role="alert" className="text-sm text-red-300">{saveMessage.text}</p>}
      </form>

      {/* Referrals */}
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {[
            ["Pending", counts.pending],
            ["Eligible (review)", counts.eligible],
            ["Rewarded", counts.rewarded],
            ["Total credited", data ? formatRupees(data.total_credited) : undefined],
          ].map(([label, value]) => (
            <div key={label} className="rounded-2xl border border-white/10 bg-[#0d0d0d] p-3">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-white/40">{label}</p>
              <p className="mt-1 text-xl font-black text-white">{value ?? "—"}</p>
            </div>
          ))}
        </div>

        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex gap-1 overflow-x-auto rounded-2xl border border-white/10 bg-white/5 p-1" role="tablist" aria-label="Referral status">
            {STATUS_TABS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={statusFilter === tab.id}
                onClick={() => { setStatusFilter(tab.id); setPage(1) }}
                className={`min-h-10 whitespace-nowrap rounded-xl px-4 text-sm font-bold transition ${statusFilter === tab.id ? "bg-yellow-400 text-black" : "text-white/55 hover:text-white"}`}
              >
                {tab.label}
              </button>
            ))}
          </div>
          <form onSubmit={submitSearch} className="flex gap-2">
            <div className="relative flex-1 lg:w-64">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-white/30" aria-hidden="true" />
              <input
                value={draftSearch}
                onChange={(event) => setDraftSearch(event.target.value)}
                placeholder="Username or referral code"
                className="min-h-11 w-full rounded-xl border border-white/10 bg-black/30 pl-9 pr-3 text-white outline-none focus:border-yellow-400/60"
              />
            </div>
            <button type="submit" className="min-h-11 rounded-xl border border-white/10 bg-white/5 px-4 font-semibold text-white hover:bg-white/10">Search</button>
          </form>
        </div>

        {loadError ? (
          <div role="alert" className="rounded-2xl border border-red-400/30 bg-red-500/10 p-4 text-red-200">
            {loadError} <button type="button" onClick={loadList} className="ml-2 underline">Try again</button>
          </div>
        ) : loading ? (
          <div className="space-y-3">{[1, 2].map((item) => <div key={item} className="h-24 animate-pulse rounded-2xl bg-white/5" />)}</div>
        ) : data.items.length === 0 ? (
          <p className="rounded-3xl border-2 border-dashed border-white/10 p-10 text-center text-white/50">No referrals found.</p>
        ) : (
          <ul className="space-y-3">
            {data.items.map((referral) => (
              <li key={referral.id} className="rounded-2xl border border-white/10 bg-white/5 p-4">
                <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                  <div className="grid flex-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="min-w-0">
                      <p className="text-[10px] font-bold uppercase tracking-wider text-white/30">Referrer</p>
                      <p className="truncate font-bold text-white">{referral.referrer.username}</p>
                      <p className="font-mono text-xs text-yellow-300">{referral.referrer.code}</p>
                    </div>
                    <div className="min-w-0">
                      <p className="text-[10px] font-bold uppercase tracking-wider text-white/30">Referred user</p>
                      <p className="truncate font-bold text-white">{referral.referred.username}</p>
                      <p className="text-xs text-white/45">{formatShortDate(referral.created_at)}</p>
                    </div>
                    <div className="min-w-0">
                      <p className="text-[10px] font-bold uppercase tracking-wider text-white/30">Order</p>
                      {referral.order ? (
                        <>
                          <p className="font-bold text-white">{referral.order.ref} · {formatRupees(referral.order.amount)}</p>
                          <p className="text-xs text-white/45">{referral.order.status.replaceAll("_", " ")} · payment {referral.order.payment_status.replaceAll("_", " ")}</p>
                        </>
                      ) : (
                        <p className="text-sm text-white/40">No order yet</p>
                      )}
                    </div>
                    <div className="min-w-0">
                      <p className="text-[10px] font-bold uppercase tracking-wider text-white/30">Reward</p>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-black text-white">{referral.reward_amount == null ? "—" : formatRupees(referral.reward_amount)}</span>
                        <StatusChip status={referral.status} label={referral.status_label} />
                      </div>
                      {referral.wallet_txn_ref && <p className="break-all font-mono text-[10px] text-white/30">{referral.wallet_txn_ref}</p>}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2 lg:justify-end">
                    {(ACTIONS_BY_STATUS[referral.status] || []).map((item) => (
                      <button
                        key={item.action}
                        type="button"
                        onClick={() => setDialog({ referral, action: item.action })}
                        className="min-h-11 rounded-xl border border-white/15 bg-white/5 px-4 text-sm font-semibold text-white transition hover:border-yellow-400/50"
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                </div>
                {referral.review_note && (
                  <p className="mt-3 border-t border-white/10 pt-3 text-xs text-white/55">
                    <span className="font-semibold text-white/70">Review note{referral.reviewed_by ? ` (${referral.reviewed_by})` : ""}:</span> {referral.review_note}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}

        {data && data.pages > 1 && (
          <div className="flex items-center justify-between text-sm text-white/60">
            <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)} className="inline-flex items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 py-2 font-semibold disabled:opacity-40">
              <ChevronLeft className="h-4 w-4" aria-hidden="true" /> Previous
            </button>
            <span>Page {data.page} of {data.pages}</span>
            <button type="button" disabled={page >= data.pages} onClick={() => setPage(page + 1)} className="inline-flex items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 py-2 font-semibold disabled:opacity-40">
              Next <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        )}
      </div>

      {dialog && (
        <ReviewDialog
          key={`${dialog.action}-${dialog.referral.id}`}
          referral={dialog.referral}
          action={dialog.action}
          onClose={() => setDialog(null)}
          onDone={() => { setDialog(null); loadList() }}
        />
      )}
    </div>
  )
}

export default ReferralManager
