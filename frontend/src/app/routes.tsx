import type { RouteObject } from 'react-router'
import { AdminLayout } from '../features/admin/AdminLayout'
import { AppealReviewPage } from '../features/admin/AppealReviewPage'
import { AppealsPage } from '../features/admin/AppealsPage'
import { AuditLogPage } from '../features/admin/AuditLogPage'
import { CommentReportReviewPage } from '../features/admin/CommentReportReviewPage'
import { CommentReportsPage } from '../features/admin/CommentReportsPage'
import { DeedScoringAdminPage } from '../features/admin/DeedScoringAdminPage'
import { FraudCaseReviewPage } from '../features/admin/FraudCaseReviewPage'
import { FraudCasesPage } from '../features/admin/FraudCasesPage'
import { PhotoReportReviewPage } from '../features/admin/PhotoReportReviewPage'
import { OverrideRequestsPage } from '../features/admin/OverrideRequestsPage'
import { PhotoReportsPage } from '../features/admin/PhotoReportsPage'
import { UserScoringAdminPage } from '../features/admin/UserScoringAdminPage'
import { ForgotPasswordPage } from '../features/auth/ForgotPasswordPage'
import { LoginPage } from '../features/auth/LoginPage'
import { SignupPage } from '../features/auth/SignupPage'
import { VerifyEmailPage } from '../features/auth/VerifyEmail'
import { DeedDetailPage } from '../features/deeds/DeedDetailPage'
import { EditDeedPage } from '../features/deeds/EditDeedPage'
import { MyDeedsPage } from '../features/deeds/MyDeedsPage'
import { ConnectionsPage } from '../features/feed/ConnectionsPage'
import { DeedPage } from '../features/feed/DeedPage'
import { PublicDeedPage } from '../features/feed/PublicDeedPage'
import { SavedPage } from '../features/feed/SavedPage'
import { HomePage } from '../features/home/HomePage'
import { CommunityGuidelinesPage } from '../features/legal/CommunityGuidelinesPage'
import { PrivacyPage, TermsPage } from '../features/legal/LegalPages'
import { PhotoGuidelinesPage } from '../features/legal/PhotoGuidelinesPage'
import { OnboardingPage } from '../features/onboarding/OnboardingPage'
import { ProfilePage } from '../features/profile/ProfilePage'
import { PublicProfilePage } from '../features/profile/PublicProfilePage'
import { NotificationSettingsPage } from '../features/notifications/NotificationSettingsPage'
import { NotificationsPage } from '../features/notifications/NotificationsPage'
import { ReviewsPage } from '../features/reviews/ReviewsPage'
import { MyQrPage } from '../features/qr/MyQrPage'
import { ManualCodePage } from '../features/report/ManualCodePage'
import { ReportHubPage } from '../features/report/ReportHubPage'
import { ReportLayout } from '../features/report/ReportLayout'
import { ScanCameraPage } from '../features/report/ScanCameraPage'
import { ScanDeedPage } from '../features/report/ScanDeedPage'
import { ScanLandingPage, ScanLinkPage } from '../features/report/ScanLandingPage'
import { ShareComposerPage } from '../features/showcase/ShareComposerPage'
import { SharedPagesPage } from '../features/showcase/SharedPagesPage'
import { SelfLogFormPage } from '../features/selflog/SelfLogFormPage'
import { SelfLogsPage } from '../features/selflog/SelfLogsPage'
import { LeaderboardPage } from '../features/scoring/LeaderboardPage'
import { MyPointsPage } from '../features/scoring/MyPointsPage'
import { GeoMapPage } from '../features/geo/GeoMapPage'
import { InvitePage } from '../features/referral/InvitePage'
import { InvitationsPage } from '../features/referral/InvitationsPage'
import { InviteTokenRedirect } from '../features/referral/InviteTokenRedirect'
import { JoinRedirect } from '../features/referral/JoinRedirect'
import { RecognisePage } from '../features/referral/RecognisePage'
import { NotFoundPage } from './NotFoundPage'
import { RedirectIfAuthed, RequireAuth, RequireOnboarded, RequireRole } from './guards'
import { Layout } from './Layout'

const ADMIN_ROLES = ['moderator', 'admin'] as const
const ADMIN_ONLY = ['admin'] as const

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      { path: '/', element: <HomePage /> },
      // M6B: the email-verification link works signed in or out.
      { path: '/verify-email', element: <VerifyEmailPage /> },
      // M7A: the friendly invite link redirects into sign-up carrying ?ref.
      { path: '/join', element: <JoinRedirect /> },
      // M7B: a scanned in-person QR opens /invite/{token}; carry it into sign-up.
      { path: '/invite/:token', element: <InviteTokenRedirect /> },
      {
        element: <RedirectIfAuthed />,
        children: [
          { path: '/signup', element: <SignupPage /> },
          { path: '/login', element: <LoginPage /> },
          { path: '/forgot-password', element: <ForgotPasswordPage /> },
        ],
      },
      {
        element: <RequireAuth />,
        children: [
          { path: '/onboarding', element: <OnboardingPage /> },
          { path: '/profile', element: <ProfilePage /> },
          // My deeds (M2-DESIGN §5.2): open to any signed-in user, like Profile.
          { path: '/me/deeds', element: <MyDeedsPage /> },
          { path: '/me/deeds/:id', element: <DeedDetailPage /> },
          // M3 feed (M3-DESIGN §6.2): readable before onboarding; writes prompt to finish (D44).
          { path: '/deeds/:id', element: <DeedPage /> },
          { path: '/me/saved', element: <SavedPage /> },
          { path: '/me/connections', element: <ConnectionsPage /> },
          // M4 scoring screens (M4-DESIGN §6.2): owner-only points, members' leaderboards.
          { path: '/me/points', element: <MyPointsPage /> },
          { path: '/leaderboard', element: <LeaderboardPage /> },
          { path: '/leaderboard/:regionCode', element: <LeaderboardPage /> },
          // M6d geographic map: anonymous deed activity + fair area-vs-area rankings.
          { path: '/map', element: <GeoMapPage /> },
          // M5 member reviews (M5-DESIGN §6.2): explanation requests and decision notices.
          { path: '/me/reviews', element: <ReviewsPage /> },
          // M6 in-app notifications (M6-DESIGN §6.1, D113–D114).
          { path: '/notifications', element: <NotificationsPage /> },
          { path: '/settings/notifications', element: <NotificationSettingsPage /> },
          // M6C achievement sharing (M6C-DESIGN §3.2–3.3). The composer shows the setup prompt
          // before onboarding (§3.1). The public share page `/s/{code}` is served by the API
          // (D128, proxied in vite.config.ts), so no route here may start with `/s/`.
          { path: '/me/share', element: <ShareComposerPage /> },
          { path: '/me/shares', element: <SharedPagesPage /> },
          // M7B: confirm/decline in-person invitations and add an optional recognition note.
          { path: '/me/invitations', element: <InvitationsPage /> },
        ],
      },
      {
        element: <RequireOnboarded />,
        children: [
          { path: '/me/qr', element: <MyQrPage /> },
          { path: '/invite', element: <InvitePage /> },
          // M7B: show the rotating in-person invite QR (onboarded members only).
          { path: '/recognise', element: <RecognisePage /> },
          { path: '/me/deeds/:id/edit', element: <EditDeedPage /> },
          { path: '/me/self-logs', element: <SelfLogsPage /> },
          { path: '/me/self-logs/new', element: <SelfLogFormPage /> },
          { path: '/me/self-logs/:id/edit', element: <SelfLogFormPage /> },
          {
            // Record a deed (M2-DESIGN §5.2). The layout keeps the witness's position while
            // they move between these pages.
            element: <ReportLayout />,
            children: [
              { path: '/report', element: <ReportHubPage /> },
              { path: '/report/scan', element: <ScanCameraPage /> },
              { path: '/report/code', element: <ManualCodePage /> },
              { path: '/report/scan/:scanId', element: <ScanDeedPage /> },
              { path: '/scan/:token', element: <ScanLandingPage /> },
              { path: '/report/link', element: <ScanLinkPage /> },
            ],
          },
        ],
      },
      {
        // Report review (M3-DESIGN §6.2): moderators and admins (Q34); others see NotFound.
        element: <RequireRole roles={ADMIN_ROLES} />,
        children: [
          {
            element: <AdminLayout />,
            children: [
              { path: '/admin/photo-reports', element: <PhotoReportsPage /> },
              { path: '/admin/photo-reports/:caseId', element: <PhotoReportReviewPage /> },
              { path: '/admin/comment-reports', element: <CommentReportsPage /> },
              { path: '/admin/comment-reports/:caseId', element: <CommentReportReviewPage /> },
              {
                // M5 fraud and review (M5-DESIGN §6.1, D90): admins only; moderators see NotFound.
                element: <RequireRole roles={ADMIN_ONLY} />,
                children: [
                  { path: '/admin/fraud', element: <FraudCasesPage /> },
                  { path: '/admin/fraud/:caseId', element: <FraudCaseReviewPage /> },
                  { path: '/admin/appeals', element: <AppealsPage /> },
                  { path: '/admin/appeals/:appealId', element: <AppealReviewPage /> },
                  { path: '/admin/audit', element: <AuditLogPage /> },
                  { path: '/admin/scoring/deeds/:deedId', element: <DeedScoringAdminPage /> },
                  { path: '/admin/users/:handle', element: <UserScoringAdminPage /> },
                  {
                    path: '/admin/scoring/override-requests',
                    element: <OverrideRequestsPage />,
                  },
                ],
              },
            ],
          },
        ],
      },
      { path: '/d/:id', element: <PublicDeedPage /> },
      { path: '/u/:handle', element: <PublicProfilePage /> },
      { path: '/community-guidelines', element: <CommunityGuidelinesPage /> },
      // SEO (docs/SEO-DESIGN.md §2): the canonical public guidelines URL reuses the same page.
      { path: '/guidelines', element: <CommunityGuidelinesPage /> },
      { path: '/photo-guidelines', element: <PhotoGuidelinesPage /> },
      { path: '/terms', element: <TermsPage /> },
      { path: '/privacy', element: <PrivacyPage /> },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
]
