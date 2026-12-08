import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { Navigate, useNavigate } from 'react-router-dom'
import { z } from 'zod'

import { FormError } from '@/components/form-error'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select-native'
import { useAuth } from '@/hooks/use-auth'
import { apiFetch, setActiveOrganizationId } from '@/lib/api-client'
import { describeApiError } from '@/lib/error-messages'
import type { Organization } from '@/types/api'

const CURRENCIES: Array<{ code: string; label: string }> = [
  { code: 'USD', label: 'USD — US Dollar' },
  { code: 'EUR', label: 'EUR — Euro' },
  { code: 'GBP', label: 'GBP — British Pound' },
  { code: 'JPY', label: 'JPY — Japanese Yen' },
  { code: 'CNY', label: 'CNY — Chinese Yuan' },
  { code: 'INR', label: 'INR — Indian Rupee' },
  { code: 'BDT', label: 'BDT — Bangladeshi Taka' },
  { code: 'AUD', label: 'AUD — Australian Dollar' },
  { code: 'CAD', label: 'CAD — Canadian Dollar' },
  { code: 'CHF', label: 'CHF — Swiss Franc' },
  { code: 'AED', label: 'AED — UAE Dirham' },
  { code: 'SAR', label: 'SAR — Saudi Riyal' },
  { code: 'SGD', label: 'SGD — Singapore Dollar' },
  { code: 'BRL', label: 'BRL — Brazilian Real' },
  { code: 'MXN', label: 'MXN — Mexican Peso' },
  { code: 'ZAR', label: 'ZAR — South African Rand' },
  { code: 'NGN', label: 'NGN — Nigerian Naira' },
  { code: 'KES', label: 'KES — Kenyan Shilling' },
  { code: 'KRW', label: 'KRW — South Korean Won' },
  { code: 'PKR', label: 'PKR — Pakistani Rupee' },
]

const FALLBACK_TIMEZONES = [
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Berlin',
  'Asia/Dubai',
  'Asia/Karachi',
  'Asia/Dhaka',
  'Asia/Kolkata',
  'Asia/Shanghai',
  'Asia/Tokyo',
  'Australia/Sydney',
]

function timezoneOptions(): string[] {
  let zones = FALLBACK_TIMEZONES
  const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] }
  if (typeof intl.supportedValuesOf === 'function') {
    try {
      zones = intl.supportedValuesOf('timeZone')
    } catch {
      // fall through to the static list
    }
  }
  // V8's timeZone list does not include the canonical 'UTC' alias — add it so
  // the guaranteed-valid default is always selectable.
  return zones.includes('UTC') ? zones : ['UTC', ...zones]
}

function defaultTimezone(options: string[]): string {
  try {
    const local = Intl.DateTimeFormat().resolvedOptions().timeZone
    if (local && options.includes(local)) {
      return local
    }
  } catch {
    // fall through to UTC
  }
  return 'UTC'
}

const stepOneSchema = z.object({
  name: z.string().trim().min(1, 'Enter an organization name').max(200),
  industry: z.string().trim().max(100),
})

const stepTwoSchema = z.object({
  currency: z.string().regex(/^[A-Za-z]{3}$/, 'Choose a currency'),
  timezone: z.string().min(1, 'Choose a timezone'),
})

type StepOneForm = z.infer<typeof stepOneSchema>
type StepTwoForm = z.infer<typeof stepTwoSchema>

export function OnboardingPage() {
  const { memberships, reloadMemberships } = useAuth()
  const navigate = useNavigate()
  const [step, setStep] = useState<1 | 2>(1)
  const [error, setError] = useState<string | null>(null)
  const [orgName, setOrgName] = useState('')
  const [industry, setIndustry] = useState('')

  const timezones = timezoneOptions()
  const defaultTz = defaultTimezone(timezones)

  const stepOne = useForm<StepOneForm>({
    resolver: zodResolver(stepOneSchema),
    defaultValues: { name: '', industry: '' },
  })
  const stepTwo = useForm<StepTwoForm>({
    resolver: zodResolver(stepTwoSchema),
    defaultValues: { currency: 'USD', timezone: defaultTz },
  })

  const onSubmitStepOne = stepOne.handleSubmit((values) => {
    setError(null)
    setOrgName(values.name.trim())
    setIndustry(values.industry.trim())
    setStep(2)
  })

  const onSubmitStepTwo = stepTwo.handleSubmit(async (values) => {
    setError(null)
    try {
      const organization = await apiFetch<Organization>('/organizations', {
        method: 'POST',
        body: {
          name: orgName,
          industry: industry || undefined,
          currency: values.currency.toUpperCase(),
          timezone: values.timezone,
        },
      })
      await reloadMemberships()
      setActiveOrganizationId(organization.id)
      navigate('/app', { replace: true })
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  if (memberships.length > 0) {
    return <Navigate to="/app" replace />
  }

  return (
    <div className="bg-background flex min-h-screen items-center justify-center px-4">
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle>Create your organization</CardTitle>
          <CardDescription>
            Step {step} of 2 — {step === 1 ? 'the basics' : 'currency and timezone'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {step === 1 ? (
            <form onSubmit={onSubmitStepOne} className="flex flex-col gap-4" noValidate>
              <div className="flex flex-col gap-2">
                <Label htmlFor="onboarding-name">Organization name</Label>
                <Input
                  id="onboarding-name"
                  autoComplete="organization"
                  aria-invalid={stepOne.formState.errors.name ? true : undefined}
                  {...stepOne.register('name')}
                />
                {stepOne.formState.errors.name && (
                  <p className="text-destructive text-sm">{stepOne.formState.errors.name.message}</p>
                )}
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="onboarding-industry">Industry (optional)</Label>
                <Input
                  id="onboarding-industry"
                  aria-invalid={stepOne.formState.errors.industry ? true : undefined}
                  {...stepOne.register('industry')}
                />
                {stepOne.formState.errors.industry && (
                  <p className="text-destructive text-sm">
                    {stepOne.formState.errors.industry.message}
                  </p>
                )}
              </div>
              <FormError message={error} />
              <Button type="submit">Continue</Button>
            </form>
          ) : (
            <form onSubmit={onSubmitStepTwo} className="flex flex-col gap-4" noValidate>
              <div className="flex flex-col gap-2">
                <Label htmlFor="onboarding-currency">Currency</Label>
                <Select id="onboarding-currency" {...stepTwo.register('currency')}>
                  {CURRENCIES.map((currency) => (
                    <option key={currency.code} value={currency.code}>
                      {currency.label}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="onboarding-timezone">Timezone</Label>
                <Select id="onboarding-timezone" {...stepTwo.register('timezone')}>
                  {timezones.map((tz) => (
                    <option key={tz} value={tz}>
                      {tz}
                    </option>
                  ))}
                </Select>
              </div>
              <FormError message={error} />
              <div className="flex gap-2">
                <Button type="button" variant="outline" onClick={() => setStep(1)}>
                  Back
                </Button>
                <Button type="submit" disabled={stepTwo.formState.isSubmitting} className="flex-1">
                  Create organization
                </Button>
              </div>
            </form>
          )}
        </CardContent>
      </Card>
    </div>
  )
}