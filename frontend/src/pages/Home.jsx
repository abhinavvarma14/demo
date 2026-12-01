import { useEffect, useMemo, useRef, useState } from "react"
import { useNavigate } from "react-router-dom"
import { LayoutGrid, Search, Upload } from "lucide-react"
import API from "../api/api"
import BookCard from "../components/BookCard"
import EmptyState from "../components/EmptyState"
import SearchBar from "../components/SearchBar"
import TopBannerCarousel from "../components/TopBannerCarousel"
import toast from "react-hot-toast"
import { getApiErrorMessage } from "../utils/apiError"
import { prefetchRoute } from "../utils/routePrefetch"

const HOME_FILTER_KEY = "batprint-home-filters"
const noBooksImage = "/empty-states/no-books.png"
const noBooksAvailableImage = "/empty-states/no-books-available.png"
const refreshImage = "/empty-states/refresh.png"

function Home(){
  const navigate = useNavigate()
  const [books, setBooks] = useState([])
  const [search, setSearch] = useState(() => {
    try {
      return JSON.parse(sessionStorage.getItem(HOME_FILTER_KEY) || "{}").search || ""
    } catch {
      return ""
    }
  })
  const [selectedYear, setSelectedYear] = useState(() => {
    try {
      return JSON.parse(sessionStorage.getItem(HOME_FILTER_KEY) || "{}").selectedYear || "all"
    } catch {
      return "all"
    }
  })
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const searchInputRef = useRef(null)

  useEffect(() => {
    // Railway can take a moment to wake up. Do not leave visitors staring at
    // placeholder cards while the catalogue request is still in flight.
    const loadingFallback = window.setTimeout(() => setLoading(false), 900)

    const fetchBooks = async () => {
      try {
        setLoadError(false)
        const res = await API.get("/books")
        setBooks(res.data)
      } catch (error) {
        console.log(error)
        setLoadError(true)
        toast.error(getApiErrorMessage(error))
      } finally {
        setLoading(false)
      }
    }

    fetchBooks()
    return () => window.clearTimeout(loadingFallback)
  }, [])

  useEffect(() => {
    sessionStorage.setItem(HOME_FILTER_KEY, JSON.stringify({ search, selectedYear }))
  }, [search, selectedYear])

  const years = useMemo(
    () => ["all", ...new Set(books.map((book) => (book.year || "").toLowerCase()).filter(y => Boolean(y) && y !== "all"))],
    [books]
  )

  const filteredBooks = useMemo(() => {
    const searchTerm = search.trim().toLowerCase()
    return books.filter((book) => {
      const matchesSearch = book.name.toLowerCase().includes(searchTerm)
      const matchesYear = selectedYear === "all" || (book.year || "").toLowerCase() === selectedYear
      return matchesSearch && matchesYear
    })
  }, [books, search, selectedYear])

  const searchTerm = search.trim()
  const filtersActive = Boolean(searchTerm) || selectedYear !== "all"

  // "Try a Different Search": jump to the search box with the old text selected so typing replaces it.
  const focusSearch = () => {
    window.scrollTo({ top: 0, behavior: "smooth" })
    searchInputRef.current?.focus({ preventScroll: true })
    searchInputRef.current?.select()
  }

  // "Browse Categories": categories here are the year filters, so clear the search and show every year.
  const browseAll = () => {
    setSearch("")
    setSelectedYear("all")
    window.scrollTo({ top: 0, behavior: "smooth" })
  }

  return(

    <div className="pt-28 pb-24 px-4">
      <div className="mb-5">
        <SearchBar
          value={search}
          onChange={setSearch}
          inputRef={searchInputRef}
          placeholder="Search books, years, or editions"
        />
      </div>

      <div className="mb-4 flex gap-2 overflow-x-auto pb-1">
        {years.map((year) => (
          <button
            key={year}
            onClick={() => setSelectedYear(year)}
            className={`whitespace-nowrap rounded-full border px-3 py-1.5 text-xs font-semibold transition ${
              selectedYear === year
                ? "border-yellow-400 bg-yellow-400 text-black"
                : "border-white/10 bg-white/5 text-gray-300"
            }`}
          >
            {year === "all" ? "All Years" : year.toUpperCase()}
          </button>
        ))}
      </div>

      <TopBannerCarousel />

      {/* Books Grid */}

      <div className="stagger-list grid grid-cols-2 gap-3">
        {loading && (
          <>
            {[1, 2, 3, 4].map((item) => (
              <div key={item} className="bg-white/5 border border-white/10 rounded-2xl p-4 h-40 animate-pulse" />
            ))}
          </>
        )}

        {!loading && loadError && (
          <div className="empty-state-enter col-span-2 mx-auto w-full max-w-[500px]">
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="relative block w-full rounded-2xl focus:outline-none focus:ring-4 focus:ring-yellow-400/90"
              aria-label="Refresh the catalogue"
            >
              <img
                src={refreshImage}
                alt="Please refresh. Something went wrong while loading the catalogue."
                width={1230}
                height={1278}
                className="h-auto w-full select-none"
                draggable="false"
                onError={(event) => { event.currentTarget.style.display = "none" }}
              />
            </button>
          </div>
        )}

        {!loading && !loadError && filteredBooks.length === 0 && (
          filtersActive ? (
            <div className="col-span-2">
              <EmptyState
                image={noBooksImage}
                imageWidth={640}
                imageHeight={476}
                imageAlt="No books found"
                title={<>No <span className="text-yellow-400">Books</span> Found</>}
                primary={{ label: "Try a Different Search", icon: <Search className="h-[18px] w-[18px]" />, onClick: focusSearch }}
                secondary={{ label: "Browse Categories", icon: <LayoutGrid className="h-[18px] w-[18px]" />, onClick: browseAll }}
              >
                {searchTerm ? (
                  <>
                    <p>We couldn&apos;t find any books matching</p>
                    <p className="break-words font-medium text-yellow-400">&ldquo;{searchTerm}&rdquo;</p>
                  </>
                ) : (
                  <p>We couldn&apos;t find any books in this category.</p>
                )}
                <p>Try a different search or explore our categories.</p>
              </EmptyState>
            </div>
          ) : (
            <div className="empty-state-enter col-span-2 mx-auto w-full max-w-[560px]">
              <div className="relative">
                <img
                  src={noBooksAvailableImage}
                  alt="No books available right now. Upload a custom book instead."
                  width={1312}
                  height={1199}
                  className="h-auto w-full select-none"
                  draggable="false"
                  onError={(event) => { event.currentTarget.style.display = "none" }}
                />
                <button
                  type="button"
                  onClick={() => navigate("/upload")}
                  className="absolute left-[31%] top-[88%] h-[10%] w-[42%] rounded-full focus:outline-none focus-visible:ring-4 focus-visible:ring-yellow-400/90"
                  aria-label="Upload custom book"
                >
                  <span className="sr-only">Upload Custom Book</span>
                </button>
              </div>
            </div>
          )
        )}

        {filteredBooks.map((book) => (
          <BookCard key={book.id} book={book} />
        ))}

      </div>

      {/* Upload Custom PDF Card */}

      <div
        onClick={()=>navigate("/upload")}
        onMouseEnter={() => prefetchRoute("/upload")}
        onFocus={() => prefetchRoute("/upload")}
        onTouchStart={() => prefetchRoute("/upload")}
        className="premium-card premium-interactive mt-6 bg-white/5 backdrop-blur-xl border border-white/10 
        rounded-2xl p-6 flex flex-col items-center justify-center
        hover:border-yellow-400 transition cursor-pointer shadow-lg"
      >

        <Upload size={36} className="text-yellow-400 mb-3"/>

        <h2 className="text-lg font-semibold">
          Upload Custom PDF
        </h2>

        <p className="text-gray-400 text-sm mt-1 text-center">
          Can't find your book? Upload your PDF and print it.
        </p>

      </div>

    </div>

  )

}

export default Home

