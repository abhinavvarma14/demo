import { useEffect } from "react"
import { useNavigate, useParams } from "react-router-dom"
import { isLoggedIn } from "../utils/auth"
import { storeReferralCode } from "../utils/referral"

// Opened from a shared link like /refer/ABHI4K7. The code is remembered so it can be attached when the
// visitor creates an account; the backend re-validates it, so nothing here is trusted.
function ReferralLanding() {
  const { code } = useParams()
  const navigate = useNavigate()

  useEffect(() => {
    if (isLoggedIn()) {
      // Existing customers cannot be referred; just take them to the store.
      navigate("/", { replace: true })
      return
    }
    storeReferralCode(code)
    navigate("/signup", { replace: true })
  }, [code, navigate])

  return (
    <div className="px-4 pt-32 text-center text-sm text-white/50">
      Opening your invitation…
    </div>
  )
}

export default ReferralLanding
