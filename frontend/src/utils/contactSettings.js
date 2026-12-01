import { useEffect, useState } from "react"
import API from "../api/api"

const FALLBACK_CONTACT_NUMBER = "9966030017"

export const usePublicContactNumber = () => {
  const [phoneNumber, setPhoneNumber] = useState(FALLBACK_CONTACT_NUMBER)

  useEffect(() => {
    let active = true
    API.get("/contact-settings", { cache: false })
      .then((response) => {
        if (active && response.data?.phone_number) setPhoneNumber(response.data.phone_number)
      })
      .catch(() => {})
    return () => { active = false }
  }, [])

  return phoneNumber
}
