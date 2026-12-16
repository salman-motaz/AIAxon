import { useEffect, useId, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { login, providers, signup, type Account } from '@/api/auth'
import { ApiError } from '@/api/decisions'
import { Button, buttonVariants } from '@/components/ui/button'

type Mode = 'signIn' | 'signUp'

type Props = {
  onLoggedIn: (account: Account) => void
}

// After a failed Google sign-in the API sends the owner back with ?login_error=<code>.
function errorFromAddress(): string | null {
  return new URLSearchParams(window.location.search).get('login_error')
}

export function LoginScreen({ onLoggedIn }: Props) {
  const { t } = useTranslation()
  const [mode, setMode] = useState<Mode>('signIn')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(errorFromAddress)
  const [google, setGoogle] = useState(false)
  const hintId = useId() // links the password hint to the password field for screen readers

  useEffect(() => {
    let cancelled = false
    providers()
      .then((p) => {
        if (!cancelled) setGoogle(p.google)
      })
      .catch(() => {
        // Not known: just don't show the Google button. Email login still works.
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Translated message for an API error code, with a generic fallback.
  function errorText(code: string): string {
    return t(`login.errors.${code}`, { defaultValue: t('login.errors.unknown') })
  }

  async function submit(event: FormEvent) {
    event.preventDefault() // stay on the page; we send the form ourselves
    setBusy(true)
    setError(null)
    try {
      const account = mode === 'signIn' ? await login(email, password) : await signup(email, password)
      onLoggedIn(account)
    } catch (e) {
      setError(e instanceof ApiError ? e.code : 'unknown')
      setBusy(false)
    }
  }

  function switchMode() {
    setMode(mode === 'signIn' ? 'signUp' : 'signIn')
    setError(null)
  }

  return (
    <section className="flex w-full max-w-sm flex-col gap-4 text-start">
      <h2 className="text-2xl font-semibold">
        {mode === 'signIn' ? t('login.signInTitle') : t('login.signUpTitle')}
      </h2>

      <form onSubmit={submit} className="flex flex-col gap-3">
        <label className="flex flex-col gap-1">
          <span className="text-sm font-medium">{t('login.email')}</span>
          <input
            type="email"
            dir="ltr" // an email address is always written left-to-right
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="rounded-md border px-3 py-2 text-start"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-sm font-medium">{t('login.password')}</span>
          <input
            type="password"
            dir="ltr"
            autoComplete={mode === 'signIn' ? 'current-password' : 'new-password'}
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-describedby={mode === 'signUp' ? hintId : undefined}
            className="rounded-md border px-3 py-2 text-start"
          />
        </label>
        {mode === 'signUp' && (
          <p id={hintId} className="text-sm text-muted-foreground">
            {t('login.passwordHint')}
          </p>
        )}

        {error && (
          <p role="alert" className="text-sm text-destructive">
            {errorText(error)}
          </p>
        )}

        <Button type="submit" disabled={busy}>
          {mode === 'signIn' ? t('login.signIn') : t('login.signUp')}
        </Button>
      </form>

      {google && (
        // A plain link: the browser goes to the API, which sends it on to Google.
        <a href="/api/auth/google/start" className={buttonVariants({ variant: 'outline' })}>
          {t('login.google')}
        </a>
      )}

      <Button type="button" variant="link" onClick={switchMode}>
        {mode === 'signIn' ? t('login.toSignUp') : t('login.toSignIn')}
      </Button>
    </section>
  )
}
