import { useEffect, useState } from "react"
const networkBrokenImage = "/empty-states/network-broken.png"

function OfflineScreen() {
  const [offline, setOffline] = useState(() => !navigator.onLine)

  useEffect(() => {
    const showOffline = () => setOffline(true)
    const hideOffline = () => setOffline(false)

    window.addEventListener("offline", showOffline)
    window.addEventListener("online", hideOffline)
    return () => {
      window.removeEventListener("offline", showOffline)
      window.removeEventListener("online", hideOffline)
    }
  }, [])

  if (!offline) return null

  return (
    <div
      className="offline-screen fixed inset-0 z-[10000] flex items-center justify-center bg-[#090909] px-5 py-8"
      role="alert"
      aria-live="assertive"
    >
      <div className="empty-state-enter w-full max-w-[680px] text-center">
        <img
          src={networkBrokenImage}
          alt="Network broken. Please connect to the internet."
          width={1374}
          height={1145}
          className="h-auto w-full select-none"
          draggable="false"
          onError={(event) => { event.currentTarget.style.display = "none" }}
        />
        <p className="sr-only">You are offline. This page will continue automatically when your connection returns.</p>
      </div>
    </div>
  )
}

export default OfflineScreen
