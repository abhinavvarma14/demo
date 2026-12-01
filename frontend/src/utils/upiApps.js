// UPI apps shown on the checkout screen. Tapping a tile opens only that app with the payment pre-filled.
//
// Android: an `intent://` URL pinned to the app's package, so only that app can handle it.
// iOS: the app's own URL scheme (when known), otherwise the generic upi:// link and iOS picks the app.
// `more` (and any app without a known target) uses the generic upi:// link, which lets the OS list every installed UPI app.
export const UPI_APPS = [
  { id: "fampay", name: "FamPay", androidPackage: "com.fampay.in", iosScheme: null },
  { id: "phonepe", name: "PhonePe", androidPackage: "com.phonepe.app", iosScheme: "phonepe://pay" },
  { id: "paytm", name: "Paytm", androidPackage: "net.one97.paytm", iosScheme: "paytmmp://pay" },
  { id: "gpay", name: "Google Pay", androidPackage: "com.google.android.apps.nbu.paisa.user", iosScheme: "gpay://upi/pay" },
  { id: "bhim", name: "BHIM", androidPackage: "in.org.npci.upiapp", iosScheme: null },
  { id: "more", name: "More", androidPackage: null, iosScheme: null },
]

export const getUpiPlatform = (userAgent = "") => {
  if (/android/i.test(userAgent)) return "android"
  if (/iphone|ipad|ipod/i.test(userAgent)) return "ios"
  return "desktop"
}

// URLSearchParams encodes spaces as "+", which some UPI apps show literally in the payment note.
const toAppQuery = (query) => query.replace(/\+/g, "%20")

export const getUpiAppLink = (app, query, platform) => {
  const appQuery = toAppQuery(query)
  if (platform === "android" && app.androidPackage) {
    return `intent://pay?${appQuery}#Intent;scheme=upi;package=${app.androidPackage};end`
  }
  if (platform === "ios" && app.iosScheme) {
    return `${app.iosScheme}?${appQuery}`
  }
  return `upi://pay?${appQuery}`
}
