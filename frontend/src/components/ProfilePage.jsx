import { useEffect, useState } from "react"
import { AnimatePresence, motion } from "framer-motion"
import { useNavigate } from "react-router-dom"
import { ChevronRight, Gift, Star } from "lucide-react"
import API from "../api/api"
import toast from "react-hot-toast"
import { clearAuth, getUsername, isLoggedIn } from "../utils/auth"
import { getApiErrorMessage } from "../utils/apiError"
import { formatRupees } from "../utils/referral"
import { CopyButton, StatTile } from "./referral/ReferralParts"
import OrderFeedback from "./OrderFeedback"

function ProfilePage() {
  const navigate = useNavigate()
  const [referral, setReferral] = useState(null)
  const [supportThreads, setSupportThreads] = useState([])
  const [username, setUsername] = useState(getUsername() || "")
  const [loading, setLoading] = useState(true)
  const [activePanel, setActivePanel] = useState("refer")
  const [supportMessage, setSupportMessage] = useState("")
  const [supportReplies, setSupportReplies] = useState({})
  const [submittingSupport, setSubmittingSupport] = useState("")

  useEffect(() => {
    const load = async () => {
      if (!isLoggedIn()) {
        setLoading(false)
        navigate("/login", { replace: true })
        return
      }

      try {
        const [profileRes, supportRes, referralRes] = await Promise.all([
          API.get("/me"),
          API.get("/support-threads"),
          API.get("/referrals/me", { cache: false }).catch(() => null),
        ])
        setUsername(profileRes.data.username)
        setSupportThreads(supportRes.data)
        setReferral(referralRes?.data || null)
      } catch (error) {
        console.log(error)
        toast.error(getApiErrorMessage(error))
      } finally {
        setLoading(false)
      }
    }

    load()
  }, [navigate])

  const submitSupportThread = async () => {
    if (!supportMessage.trim()) {
      toast.error("Please enter your problem")
      return
    }

    try {
      setSubmittingSupport("new-thread")
      const res = await API.post("/support-threads", {
        message: supportMessage.trim(),
      })
      setSupportThreads((current) => [res.data, ...current])
      setSupportMessage("")
      setActivePanel("help")
      toast.success("Support request sent")
    } catch (error) {
      console.log(error)
      toast.error(getApiErrorMessage(error, "Failed to send support request"))
    } finally {
      setSubmittingSupport("")
    }
  }

  const replyToThread = async (threadId) => {
    const message = (supportReplies[threadId] || "").trim()
    if (!message) {
      toast.error("Please enter your reply")
      return
    }

    try {
      setSubmittingSupport(`reply-${threadId}`)
      const res = await API.post(`/support-threads/${threadId}/messages`, {
        message,
      })
      setSupportThreads((current) =>
        current.map((thread) => (thread.id === threadId ? res.data : thread))
      )
      setSupportReplies((current) => ({ ...current, [threadId]: "" }))
      toast.success("Reply sent")
    } catch (error) {
      console.log(error)
      toast.error(getApiErrorMessage(error, "Failed to send reply"))
    } finally {
      setSubmittingSupport("")
    }
  }

  const handleLogout = () => {
    clearAuth()
    toast.success("Logged out successfully")
    navigate("/login")
  }

  return (
    <div className="px-4 pb-28 pt-24">
      <div className="premium-card rounded-[28px] border border-white/10 bg-[#111111] p-5 shadow-[0_24px_60px_rgba(0,0,0,0.28)] backdrop-blur-xl">
        <p className="text-xs uppercase tracking-[0.34em] text-white/35">
          Profile
        </p>
        <h1 className="mt-2 text-2xl font-semibold text-white">
          Hello, {username || "there"}
        </h1>
        <p className="mt-2 text-sm text-white/55">
          Refer friends, track your orders and chat with support from one place.
        </p>

        <div className="mt-5 grid gap-3">
          <div className="premium-card rounded-2xl border border-white/10 bg-black/20 p-4">
            <p className="text-sm text-white/45">User details</p>
            <p className="mt-2 text-lg font-medium text-white">{username}</p>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <button
              onClick={() => setActivePanel("refer")}
              className={`rounded-2xl border p-4 text-left transition ${
                activePanel === "refer"
                  ? "border-yellow-400 bg-yellow-400/10 text-yellow-400"
                  : "border-white/10 bg-black/20 text-white"
              }`}
            >
              <p className="text-sm font-semibold">Refer &amp; Earn</p>
              <p className="mt-1 text-xs text-white/60">Invite and earn rewards</p>
            </button>

            <button
              onClick={() => setActivePanel("feedback")}
              className={`rounded-2xl border p-4 text-left transition ${
                activePanel === "feedback"
                  ? "border-yellow-400 bg-yellow-400/10 text-yellow-400"
                  : "border-white/10 bg-black/20 text-white"
              }`}
            >
              <Star className="h-4 w-4" aria-hidden="true" />
              <p className="mt-2 text-sm font-semibold">Feedback</p>
              <p className="mt-1 text-xs text-white/60">Help us improve</p>
            </button>

            <button
              onClick={() => navigate("/orders")}
              className="rounded-2xl border border-white/10 bg-black/20 p-4 text-left text-white transition hover:border-yellow-400/40"
            >
              <p className="text-sm font-semibold">Orders</p>
              <p className="mt-1 text-xs text-white/60">View status updates</p>
            </button>

            <button
              onClick={() => setActivePanel("help")}
              className={`rounded-2xl border p-4 text-left transition ${
                activePanel === "help"
                  ? "border-yellow-400 bg-yellow-400/10 text-yellow-400"
                  : "border-white/10 bg-black/20 text-white"
              }`}
            >
              <p className="text-sm font-semibold">Support</p>
              <p className="mt-1 text-xs text-white/60">Share your issue here</p>
            </button>
          </div>

          <button
            type="button"
            onClick={() => navigate("/profile/referrals")}
            className="premium-card flex items-center justify-between rounded-2xl border border-white/10 bg-black/20 p-4 text-left text-white transition hover:border-yellow-400/40"
          >
            <span>
              <span className="block text-sm font-semibold">My Referrals</span>
              <span className="mt-1 block text-xs text-white/60">Invite friends, track rewards and your balance</span>
            </span>
            <ChevronRight className="h-4 w-4 shrink-0 text-white/50" aria-hidden="true" />
          </button>
        </div>
      </div>

      <AnimatePresence mode="wait">
        {activePanel === "refer" && (
          <motion.div
            key="refer-panel"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            className="mt-6 rounded-[28px] border border-white/10 bg-[#111111] p-5 shadow-[0_24px_60px_rgba(0,0,0,0.28)] backdrop-blur-xl"
          >
            <div className="flex items-center gap-3">
              <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full border border-yellow-400/30 bg-yellow-400/10">
                <Gift className="h-5 w-5 text-yellow-300" aria-hidden="true" />
              </span>
              <h2 className="text-xl font-semibold text-white">Refer &amp; Earn</h2>
            </div>

            {loading && <div className="mt-4 h-40 rounded-2xl bg-white/10 animate-pulse" />}

            {!loading && !referral && (
              <p className="mt-4 text-sm text-white/55">Referral details aren&apos;t available right now.</p>
            )}

            {!loading && referral && (
              <>
                <div className="mt-4 grid grid-cols-2 gap-3">
                  <StatTile label="Available balance" value={formatRupees(referral.wallet.available)} hint="Use it in your cart" highlight />
                  <StatTile label="Pending rewards" value={formatRupees(referral.wallet.pending_rewards)} hint="Credited after approval" />
                </div>
                <div className="mt-3 flex items-center justify-between gap-3 rounded-2xl border border-yellow-400/25 bg-black/30 px-4 py-3">
                  <div className="min-w-0">
                    <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-white/40">Referral code</p>
                    <p className="mt-0.5 font-mono text-xl font-bold tracking-widest text-yellow-300">{referral.code}</p>
                  </div>
                  <CopyButton text={referral.link} label="Copy link" copiedLabel="Link copied" />
                </div>
                <button
                  type="button"
                  onClick={() => navigate("/refer-and-earn")}
                  className="mt-3 flex w-full items-center justify-between rounded-2xl border border-white/10 bg-black/20 p-4 text-left text-sm font-semibold text-white transition hover:border-yellow-400/40"
                >
                  Invite friends &amp; see how it works
                  <ChevronRight className="h-4 w-4 shrink-0 text-white/50" aria-hidden="true" />
                </button>
              </>
            )}
          </motion.div>
        )}

        {activePanel === "help" && (
          <motion.div
            key="help-panel"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            className="mt-6 rounded-[28px] border border-white/10 bg-[#111111] p-5 shadow-[0_24px_60px_rgba(0,0,0,0.28)] backdrop-blur-xl"
          >
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-xl font-semibold text-white">
                Support
              </h2>
              <span className="rounded-full border border-white/10 bg-black/20 px-3 py-1 text-xs font-semibold text-white/65">
                {supportThreads.length} threads
              </span>
            </div>

            <div className="mt-4 rounded-2xl border border-white/10 bg-black/20 p-4">
              <p className="text-sm text-white/60">
                Share your issue here. You can also include contact details if that helps support resolve it faster.
              </p>
              <textarea
                value={supportMessage}
                onChange={(event) => setSupportMessage(event.target.value)}
                rows={4}
                placeholder="Describe your issue... You can also add contact details."
                className="mt-3 w-full rounded-2xl border border-white/10 bg-black/20 p-3 text-sm text-white outline-none"
              />
              <button
                onClick={submitSupportThread}
                disabled={submittingSupport === "new-thread"}
                className="mt-3 rounded-xl bg-yellow-400 px-4 py-2 font-semibold text-black"
              >
                {submittingSupport === "new-thread" ? "Sending..." : "Send To Support"}
              </button>
            </div>

            {supportThreads.length === 0 && (
              <p className="mt-4 text-sm text-white/55">
                No support requests yet
              </p>
            )}

            {supportThreads.map((thread) => (
              <div key={thread.id} className="mt-4 rounded-2xl border border-white/10 bg-black/20 p-4">
                <div className="flex items-center justify-between gap-3">
                  <p className="text-sm font-semibold text-white">Query #{thread.id}</p>
                  <span className="rounded-full bg-white/10 px-3 py-1 text-xs capitalize text-yellow-400">
                    {thread.status}
                  </span>
                </div>

                <div className="mt-3 space-y-3">
                  {(thread.messages || []).map((message) => (
                    <div
                      key={message.id}
                      className={`rounded-2xl px-3 py-2 text-sm ${
                        message.sender_role === "admin"
                          ? "bg-yellow-400/10 text-yellow-300"
                          : "bg-white/10 text-white/75"
                      }`}
                    >
                      <p className="text-xs uppercase tracking-[0.24em] text-white/45">
                        {message.sender_role === "admin" ? "Support" : "Your Message"}
                      </p>
                      <p className="mt-1">{message.message}</p>
                    </div>
                  ))}
                </div>

                <div className="mt-3">
                  <textarea
                    value={supportReplies[thread.id] || ""}
                    onChange={(event) =>
                      setSupportReplies((current) => ({
                        ...current,
                        [thread.id]: event.target.value,
                      }))
                    }
                    rows={3}
                    placeholder="Add more details or contact info..."
                    className="w-full rounded-2xl border border-white/10 bg-black/20 p-3 text-sm text-white outline-none"
                  />
                  <button
                    onClick={() => replyToThread(thread.id)}
                    disabled={submittingSupport === `reply-${thread.id}`}
                    className="mt-3 rounded-xl border border-white/10 bg-white/10 px-4 py-2 text-sm font-semibold text-white"
                  >
                    {submittingSupport === `reply-${thread.id}` ? "Sending..." : "Reply"}
                  </button>
                </div>
              </div>
            ))}
          </motion.div>
        )}

        {activePanel === "feedback" && (
          <motion.div
            key="feedback-panel"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            className="mt-6 rounded-[28px] border border-white/10 bg-[#111111] p-5 shadow-[0_24px_60px_rgba(0,0,0,0.28)] backdrop-blur-xl"
          >
            <OrderFeedback />
          </motion.div>
        )}
      </AnimatePresence>

      <button
        onClick={handleLogout}
        className="mt-6 w-full rounded-xl bg-red-500 py-3 font-semibold text-white transition hover:bg-red-600"
      >
        Logout
      </button>
    </div>
  )
}

export default ProfilePage
