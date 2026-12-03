/** /join?ref=<handle> (M7A): the friendly invite URL. Carry the ref into sign-up. A signed-in
 * visitor is sent on to the home page by the sign-up route's guard. */

import { Navigate, useSearchParams } from 'react-router'

export function JoinRedirect() {
  const [params] = useSearchParams()
  const query = params.toString()
  return <Navigate to={`/signup${query ? `?${query}` : ''}`} replace />
}
