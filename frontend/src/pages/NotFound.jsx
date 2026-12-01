import { useNavigate } from "react-router-dom"
const notFoundImage = "/empty-states/not-found.png"

function ImageLink({ label, onClick, className }) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      className={`absolute rounded-xl focus:outline-none focus-visible:ring-4 focus-visible:ring-yellow-400/90 ${className}`}
    >
      <span className="sr-only">{label}</span>
    </button>
  )
}

function NotFound() {
  const navigate = useNavigate()
  const goTo = (path) => () => navigate(path)

  return (
    <div className="flex min-h-[calc(100vh-11rem)] items-center justify-center px-4 pb-20 pt-24">
      <div className="empty-state-enter relative w-full max-w-[610px]">
        <img
          src={notFoundImage}
          alt="404 page not found. BatPrint mascot is holding a map."
          width={1222}
          height={1287}
          className="h-auto w-full select-none"
          draggable="false"
          onError={(event) => { event.currentTarget.style.display = "none" }}
        />
        <ImageLink label="Go to home" onClick={goTo("/")} className="left-[37%] top-[86.5%] h-[7.5%] w-[27%]" />
        <ImageLink label="Browse books" onClick={goTo("/")} className="left-[3%] top-[26%] h-[15%] w-[23%]" />
        <ImageLink label="Open cart" onClick={goTo("/cart")} className="left-[80%] top-[28%] h-[9%] w-[19%]" />
        <ImageLink label="View orders" onClick={goTo("/orders")} className="left-[80%] top-[37%] h-[8%] w-[19%]" />
      </div>
    </div>
  )
}

export default NotFound
