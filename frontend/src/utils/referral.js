// A referral link (/refer/CODE) lands on a page that remembers the code here until the visitor signs up.
const REFERRAL_CODE_KEY = "batprint.referralCode"
const REFERRAL_CODE_MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000

export const normalizeReferralCode = (value) => {
  const code = String(value || "").trim().toUpperCase()
  return /^[A-Z0-9]{3,32}$/.test(code) ? code : ""
}

export const storeReferralCode = (value) => {
  const code = normalizeReferralCode(value)
  if (!code) return
  try {
    localStorage.setItem(REFERRAL_CODE_KEY, JSON.stringify({ code, savedAt: Date.now() }))
  } catch {
    // Storage can be unavailable (private mode); the referral simply isn't remembered.
  }
}

export const getStoredReferralCode = () => {
  try {
    const saved = JSON.parse(localStorage.getItem(REFERRAL_CODE_KEY) || "null")
    if (!saved?.code || Date.now() - Number(saved.savedAt || 0) > REFERRAL_CODE_MAX_AGE_MS) return ""
    return normalizeReferralCode(saved.code)
  } catch {
    return ""
  }
}

export const clearStoredReferralCode = () => {
  try {
    localStorage.removeItem(REFERRAL_CODE_KEY)
  } catch {
    // Nothing to clear.
  }
}

// Amounts always come from the backend in rupees; this only formats them.
export const formatRupees = (value) => {
  const amount = Number(value || 0)
  return `₹${amount.toLocaleString("en-IN", {
    minimumFractionDigits: Number.isInteger(amount) ? 0 : 2,
    maximumFractionDigits: 2,
  })}`
}

export const formatShortDate = (value) => (value
  ? new Date(value).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" })
  : "—")
