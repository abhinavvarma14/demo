import { useCallback, useEffect, useState } from "react"
import { Link } from "react-router-dom"
import { ChevronRight, Gift, Share2 } from "lucide-react"
import API from "../api/api"
import { getApiErrorMessage } from "../utils/apiError"
import { formatRupees } from "../utils/referral"
import { CopyButton, StatTile } from "../components/referral/ReferralParts"

const ELIGIBLE_STEP_TEXT = {
  approved: "An admin verifies their payment and approves the order.",
  delivered: "An admin verifies their payment and the order is delivered.",
}

function ReferAndEarn() {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")

  const load = useCallback(async () => {
    try {
      const response = await API.get("/referrals/me", { cache: false })
      setData(response.data)
      setError("")
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Unable to load your referral details."))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const share = async () => {
    const payload = { title: "BatPrint", text: data.share_message, url: data.link }
    if (navigator.share) {
      try {
        await navigator.share(payload)
        return
      } catch (shareError) {
        if (shareError?.name === "AbortError") return
      }
    }
    try {
      await navigator.clipboard.writeText(`${data.share_message} ${data.link}`)
      setNotice("Message copied — paste it into any chat.")
    } catch {
      setNotice("Sharing isn't available here. Copy the link instead.")
    }
    window.setTimeout(() => setNotice(""), 3000)
  }

  if (loading) {
    return (
      <div className="px-4 pb-28 pt-24">
        <div className="mx-auto max-w-2xl space-y-4">
          {[1, 2, 3].map((item) => <div key={item} className="h-32 animate-pulse rounded-3xl border border-white/10 bg-white/5" />)}
        </div>
      </div>
    )
  }

  if (error || !data) {
    return (
      <div className="px-4 pb-28 pt-28">
        <div role="alert" className="mx-auto max-w-2xl rounded-2xl border border-red-400/30 bg-red-500/10 p-5 text-red-200">
          <p>{error || "Unable to load your referral details."}</p>
          <button type="button" onClick={() => { setLoading(true); load() }} className="mt-3 rounded-xl bg-red-400 px-4 py-2 font-bold text-black">
            Try again
          </button>
        </div>
      </div>
    )
  }

  const { program, wallet, stats } = data
  const active = program.enabled && program.reward_amount > 0

  return (
    <div className="px-4 pb-28 pt-24">
      <div className="mx-auto max-w-2xl space-y-5">
        {/* Headline: the amount always comes from the admin configuration */}
        <section className="premium-card rounded-3xl border border-yellow-400/25 bg-[#111] p-6 text-center">
          <div className="mx-auto grid h-12 w-12 place-items-center rounded-full border border-yellow-400/30 bg-yellow-400/10">
            <Gift className="h-6 w-6 text-yellow-300" aria-hidden="true" />
          </div>
          <p className="mt-3 text-xs font-semibold uppercase tracking-[0.3em] text-yellow-300/70">Refer &amp; Earn</p>
          <h1 className="mt-2 text-2xl font-black leading-tight text-white sm:text-3xl">
            {active ? `Earn ${formatRupees(program.reward_amount)} for every eligible referral` : "Refer & Earn isn't active right now"}
          </h1>
          <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-white/55">
            {program.description || "Invite friends. Earn rewards on successful orders."}
          </p>
          {active && program.min_order_amount > 0 && (
            <p className="mt-2 text-xs text-white/40">Applies to orders of {formatRupees(program.min_order_amount)} or more.</p>
          )}
        </section>

        {/* Reward summary */}
        <section aria-label="Reward summary" className="grid grid-cols-2 gap-3">
          <StatTile label="Available balance" value={formatRupees(wallet.available)} hint={wallet.wallet_enabled ? "Use it at checkout" : "Not usable at checkout right now"} highlight />
          <StatTile label="Pending rewards" value={formatRupees(wallet.pending_rewards)} hint="Credited after approval" />
          <StatTile label="Total earned" value={formatRupees(wallet.total_earned)} />
          <StatTile label="Successful referrals" value={stats.successful_referrals} />
        </section>

        {/* Personal link */}
        <section className="premium-card rounded-3xl border border-white/10 bg-[#111] p-5">
          <h2 className="text-lg font-bold text-white">Your referral link</h2>
          <div className="mt-3 flex items-center justify-between gap-3 rounded-2xl border border-yellow-400/25 bg-black/30 px-4 py-3">
            <div className="min-w-0">
              <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-white/40">Referral code</p>
              <p className="mt-0.5 font-mono text-xl font-bold tracking-widest text-yellow-300">{data.code}</p>
            </div>
            <CopyButton text={data.code} label="Copy code" />
          </div>
          <p className="mt-3 break-all rounded-xl border border-white/10 bg-black/30 px-3 py-2.5 font-mono text-xs text-white/70">{data.link}</p>
          <p className="mt-3 text-sm text-white/55">“{data.share_message}”</p>
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <CopyButton text={data.link} label="Copy link" copiedLabel="Link copied" className="!bg-yellow-400 !text-black hover:!bg-yellow-300 border-yellow-400" />
            <button
              type="button"
              onClick={share}
              className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 text-sm font-semibold text-white transition hover:bg-white/10"
            >
              <Share2 className="h-4 w-4" aria-hidden="true" /> Share
            </button>
          </div>
          {notice && <p role="status" className="mt-3 text-sm text-emerald-300">{notice}</p>}
        </section>

        {/* How it works */}
        <section className="premium-card rounded-3xl border border-white/10 bg-[#111] p-5">
          <h2 className="text-lg font-bold text-white">How it works</h2>
          <ol className="mt-4 space-y-4">
            {[
              "Share your referral link.",
              "Your friend creates an account with it and places an eligible order.",
              ELIGIBLE_STEP_TEXT[program.eligible_status] || ELIGIBLE_STEP_TEXT.approved,
              "Your referral reward is credited to your balance. Until then it shows as pending.",
            ].map((step, index) => (
              <li key={step} className="flex items-start gap-3">
                <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full border border-yellow-400/30 bg-yellow-400/10 text-sm font-bold text-yellow-300">{index + 1}</span>
                <p className="pt-0.5 text-sm leading-relaxed text-white/70">{step}</p>
              </li>
            ))}
          </ol>
        </section>

        {/* Statistics */}
        <section aria-label="Referral statistics" className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <StatTile label="Total referrals" value={stats.total_referrals} />
          <StatTile label="Pending" value={stats.pending_referrals} />
          <StatTile label="Successful" value={stats.successful_referrals} />
          <StatTile label="Rewards earned" value={formatRupees(stats.total_earned)} />
        </section>

        <Link
          to="/profile/referrals"
          className="premium-card flex min-h-12 items-center justify-between rounded-2xl border border-white/10 bg-[#111] px-5 py-3 text-sm font-semibold text-white transition hover:border-yellow-400/40"
        >
          View my referrals &amp; wallet history
          <ChevronRight className="h-4 w-4 text-white/50" aria-hidden="true" />
        </Link>
      </div>
    </div>
  )
}

export default ReferAndEarn
