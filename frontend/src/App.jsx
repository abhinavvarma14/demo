import { lazy, Suspense } from "react"
import { BrowserRouter, Navigate, Routes, Route, useLocation } from "react-router-dom"
import Navbar from "./components/Navbar"
import BottomNav from "./components/BottomNav"
import ProtectedRoute from "./components/ProtectedRoute"
import Footer from "./components/Footer"
import StartupLoader from "./components/StartupLoader"
import OfflineScreen from "./components/OfflineScreen"
import { routeLoaders } from "./utils/routePrefetch"

const Home = lazy(routeLoaders["/"])
const Signup = lazy(routeLoaders["/signup"])
const Admin = lazy(routeLoaders["/admin"])
const Orders = lazy(routeLoaders["/orders"])
const Profile = lazy(routeLoaders["/profile"])
const Upload = lazy(routeLoaders["/upload"])
const Cart = lazy(routeLoaders["/cart"])
const Checkout = lazy(routeLoaders["/checkout"])
const Login = lazy(routeLoaders["/login"])
const OperationsWorkspace = lazy(() => import("./pages/Accountant"))
const PrivacyPolicy = lazy(routeLoaders["/privacy-policy"])
const Terms = lazy(routeLoaders["/terms"])
const RefundPolicy = lazy(routeLoaders["/refund-policy"])
const Contact = lazy(routeLoaders["/contact"])
const ReferralLanding = lazy(routeLoaders["/refer"])
const ReferAndEarn = lazy(routeLoaders["/refer-and-earn"])
const MyReferrals = lazy(routeLoaders["/profile/referrals"])
const NotFound = lazy(() => import("./pages/NotFound"))

function RouteSkeleton() {
  return (
    <div className="px-4 pb-24 pt-28">
      <div className="mx-auto grid max-w-3xl gap-4">
        <div className="h-12 rounded-2xl border border-white/10 bg-white/5 animate-pulse" />
        <div className="h-36 rounded-2xl border border-white/10 bg-white/5 animate-pulse" />
        <div className="grid grid-cols-2 gap-3">
          <div className="h-32 rounded-2xl border border-white/10 bg-white/5 animate-pulse" />
          <div className="h-32 rounded-2xl border border-white/10 bg-white/5 animate-pulse" />
        </div>
      </div>
    </div>
  )
}

function AppRoutes() {
  const location = useLocation()
  const showBottomNav = !location.pathname.startsWith("/admin") && !location.pathname.startsWith("/manager") && !location.pathname.startsWith("/accountant")

  return (
    <div className="flex min-h-screen flex-col">
      <Navbar />

      <main className="flex-1">
        <div className="route-panel">
          <Suspense fallback={<RouteSkeleton />}>
            <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/signup" element={<Signup />} />
                <Route path="/upload" element={<Upload />} />
                <Route
                  path="/profile"
                  element={
                    <ProtectedRoute>
                      <Profile />
                    </ProtectedRoute>
                  }
                />
                <Route path="/privacy-policy" element={<PrivacyPolicy />} />
                <Route path="/terms" element={<Terms />} />
                <Route path="/refund-policy" element={<RefundPolicy />} />
                <Route path="/contact" element={<Contact />} />
                <Route
                  path="/cart"
                  element={
                    <ProtectedRoute>
                      <Cart />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/checkout"
                  element={
                    <ProtectedRoute>
                      <Checkout />
                    </ProtectedRoute>
                  }
                />

                <Route path="/login" element={<Login />} />
                <Route path="/refer/:code" element={<ReferralLanding />} />
                <Route
                  path="/refer-and-earn"
                  element={
                    <ProtectedRoute>
                      <ReferAndEarn />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/profile/referrals"
                  element={
                    <ProtectedRoute>
                      <MyReferrals />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/admin/*"
                  element={
                    <ProtectedRoute role="admin">
                      <Admin />
                    </ProtectedRoute>
                  }
                />

                <Route
                  path="/orders"
                  element={
                    <ProtectedRoute>
                      <Orders />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/manager"
                  element={
                    <ProtectedRoute role={["admin", "manager"]}>
                      <OperationsWorkspace />
                    </ProtectedRoute>
                  }
                />
                <Route path="/accountant" element={<Navigate to="/manager" replace />} />
                <Route path="*" element={<NotFound />} />
            </Routes>
          </Suspense>
        </div>
      </main>

      {showBottomNav && <BottomNav />}
      <Footer />
    </div>
  )
}

function App() {

  return (

    <BrowserRouter>
      <StartupLoader />
      <OfflineScreen />
      <AppRoutes />
    </BrowserRouter>

  )

}

export default App
