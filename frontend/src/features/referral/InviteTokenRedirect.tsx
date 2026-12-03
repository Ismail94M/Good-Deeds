/** /invite/{token} (M7B): a stranger's camera opens this. Carry the single-use QR token into
 * sign-up. A signed-in visitor is sent on to the home page by the sign-up route's guard. */

import { Navigate, useParams } from 'react-router'

export function InviteTokenRedirect() {
  const { token } = useParams()
  return <Navigate to={`/signup?invite_token=${encodeURIComponent(token ?? '')}`} replace />
}
