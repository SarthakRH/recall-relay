import { useEffect, useRef } from 'react'

/** Move focus to the page heading when a screen mounts, so keyboard and screen-reader users land on it. */
export function usePageHeading<T extends HTMLElement = HTMLHeadingElement>() {
  const ref = useRef<T>(null)
  useEffect(() => {
    ref.current?.focus()
  }, [])
  return ref
}
