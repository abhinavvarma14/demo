import { useCallback, useEffect, useState } from "react"
import { Link } from "react-router-dom"
import { ChevronLeft } from "lucide-react"
import API from "../api/api"
import { getApiErrorMessage } from "../utils/apiError"
import { formatRupees, formatShortDate } from "../utils/referral"
import { CopyButton, StatTile, StatusChip } from "../components/referral/ReferralParts"

function MyReferrals() {
  const [overview, setOverview] = useState(null)
  const [history, setHistory] = useState({ items: [], page: 0, pages: 1 })
  const [transactions, setTransactions] = useState([])
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState("")

  const load = useCallback(async () => {
    try {
      const [overviewResponse, historyResponse, walletResponse] = await Promise.all([
        API.get("/referrals/me", { cache: false }),
        API.get("/referrals/my-history", { params: { page: 1 }, cache: false }),
        API.get("/wallet/transactions", { params: { page: 1, page_size: 10 }, cache: false }),
      ])
      setOverview(overviewResponse.data)
      setHistory(historyResponse.data)
      setTransactions(walletResponse.data.items)
      setError("")
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Unable to load your referrals."))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const loadMore = async () => {
    setLoadingMore(true)
    try {
      const response = await API.get("/referrals/my-history", { params: { page: history.page + 1 }, cache: false })
      setHistory((current) => ({ ...response.data, items: [...current.items, ...response.data.items] }))
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Unable to load more referrals."))
    } finally {
      setLoadingMore(false)
    }
  }

  if (loading) {
    return (
      <div className="px-4 pb-28 pt-24">
        <div className="mx-auto max-w-2xl space-y-4">
          {[1, 2, 3].map((item) => <div key={item} className="h-28 animate-pulse rounded-3xl border border-white/10 bg-white/5" />)}
        </div>
      </div>
    )
  }

  if (!overview) {
    return (
      <div className="px-4 pb-28 pt-28">
        <div role="alert" className="mx-auto max-w-2xl rounded-2xl border border-red-400/30 bg-red-500/10 p-5 text-red-200">
          <p>{error || "Unable to load your referrals."}</p>
          <button type="button" onClick={() => { setLoading(true); load() }} className="mt-3 rounded-xl bg-red-400 px-4 py-2 font-bold text-black">
            Try again
          </button>
        </div>
      </div>
    )
  }

  const { stats, wallet } = overview

  return (
    <div className="px-4 pb-28 pt-24">
      <div className="mx-auto max-w-2xl space-y-5">
        <div>
          <Link to="/profile" className="inline-flex items-center gap-1 text-sm text-white/50 transition hover:text-white">
            <ChevronLeft className="h-4 w-4" aria-hidden="true" /> Profile
          </Link>
          <h1 className="mt-2 text-2xl font-black text-white">My Referrals</h1>
        </div>

        {error && <p role="alert" className="rounded-xl border border-red-400/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">{error}</p>}

        <section className="premium-card flex items-center justify-between gap-3 rounded-2xl border border-yellow-400/25 bg-[#111] p-4">
          <div className="min-w-0">
            <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-white/40">Your referral code</p>
            <p className="mt-0.5 font-mono text-xl font-bold tracking-widest text-yellow-300">{overview.code}</p>
          </div>
          <CopyButton text={overview.link} label="Copy link" copiedLabel="Copied" />
        </section>

        <section aria-label="Referral summary" className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <StatTile label="Available balance" value={formatRupees(wallet.available)} highlight />
          <StatTile label="Total earned" value={formatRupees(stats.total_earned)} />
          <StatTile label="Total referrals" value={stats.total_referrals} />
          <StatTile label="Successful" value={stats.successful_referrals} />
          <StatTile label="Pending" value={stats.pending_referrals} hint={wallet.pending_rewards > 0 ? `${formatRupees(wallet.pending_rewards)} on the way` : undefined} />
        </section>

        <section className="premium-card rounded-3xl border border-white/10 bg-[#111] p-5">
          <h2 className="text-lg font-bold text-white">Referral history</h2>
          {history.items.length === 0 ? (
            <p className="mt-4 rounded-2xl border border-dashed border-white/10 p-6 text-center text-sm text-white/45">
              No referrals yet. Share your link to get started.
            </p>
          ) : (
            <ul className="mt-4 divide-y divide-white/10">
              {history.items.map((item) => (
                <li key={item.id} className="flex items-start justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <p className="font-mono text-sm font-semibold text-white">{item.referred}</p>
                    <p className="mt-0.5 text-xs text-white/45">
                      {formatShortDate(item.date)}{item.order_ref ? ` · ${item.order_ref}` : ""}
                    </p>
                  </div>
                  <div className="shrink-0 space-y-1 text-right">
                    <StatusChip status={item.status} label={item.status_label} />
                    {item.reward_amount != null && (
                      <p className={`text-sm font-bold ${item.status === "reversed" ? "text-orange-300 line-through" : "text-emerald-300"}`}>
                        {formatRupees(item.reward_amount)}
                      </p>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {history.page < history.pages && (
            <button
              type="button"
              onClick={loadMore}
              disabled={loadingMore}
              className="mt-3 min-h-11 w-full rounded-xl border border-white/10 bg-white/5 text-sm font-semibold text-white transition hover:bg-white/10 disabled:opacity-60"
            >
              {loadingMore ? "Loading…" : "Show more"}
            </button>
          )}
        </section>

        <section className="premium-card rounded-3xl border border-white/10 bg-[#111] p-5">
          <h2 className="text-lg font-bold text-white">Wallet activity</h2>
          {transactions.length === 0 ? (
            <p className="mt-4 rounded-2xl border border-dashed border-white/10 p-6 text-center text-sm text-white/45">
              Rewards you earn and balance you use will appear here.
            </p>
          ) : (
            <ul className="mt-4 divide-y divide-white/10">
              {transactions.map((txn) => (
                <li key={txn.txn_ref} className="flex items-start justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-white">{txn.label}{txn.order_ref ? ` · ${txn.order_ref}` : ""}</p>
                    <p className="mt-0.5 text-xs text-white/45">{formatShortDate(txn.date)} · {txn.status_label}</p>
                    <p className="mt-0.5 break-all font-mono text-[10px] text-white/30">{txn.txn_ref}</p>
                  </div>
                  <p className={`shrink-0 text-sm font-bold ${txn.direction === "credit" ? "text-emerald-300" : "text-white/80"} ${txn.status === "released" ? "line-through opacity-60" : ""}`}>
                    {txn.direction === "credit" ? "+" : "−"}{formatRupees(txn.amount)}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  )
}

export default MyReferrals
