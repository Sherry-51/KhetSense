import type { ReactNode, SVGProps } from 'react'

export type IconName =
  | 'droplet'
  | 'tank'
  | 'thermometer'
  | 'humidity'
  | 'sprout'
  | 'rain'
  | 'sun'
  | 'lock'
  | 'clock'
  | 'wifi'
  | 'wifiOff'
  | 'refresh'
  | 'play'
  | 'stop'
  | 'leaf'
  | 'chart'
  | 'flask'
  | 'alert'
  | 'info'
  | 'check'
  | 'close'
  | 'chevronDown'
  | 'arrowRight'
  | 'sliders'
  | 'cloud'

const PATHS: Record<IconName, ReactNode> = {
  droplet: (
    <>
      <path d="M12 2.8c3.5 4.2 6 7.3 6 10.3a6 6 0 0 1-12 0c0-3 2.5-6.1 6-10.3Z" />
      <path d="M9.2 13.8a2.9 2.9 0 0 0 2.2 2.7" opacity=".55" />
    </>
  ),
  tank: (
    <>
      <path d="M5 6a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2Z" />
      <path d="M5 13c2.3-1.7 4.7-1.7 7 0s4.7 1.7 7 0" />
    </>
  ),
  thermometer: (
    <>
      <path d="M14 14.6V5a2.5 2.5 0 0 0-5 0v9.6a4.5 4.5 0 1 0 5 0Z" />
      <path d="M11.5 9v8.2" />
    </>
  ),
  humidity: (
    <>
      <path d="M3 7.5c1.8-1.8 3.6-1.8 5.4 0s3.6 1.8 5.4 0 3.6-1.8 5.4 0" />
      <path d="M3 12.5c1.8-1.8 3.6-1.8 5.4 0s3.6 1.8 5.4 0 3.6-1.8 5.4 0" />
      <path d="M3 17.5c1.8-1.8 3.6-1.8 5.4 0s3.6 1.8 5.4 0 3.6-1.8 5.4 0" />
    </>
  ),
  sprout: (
    <>
      <path d="M12 21v-8" />
      <path d="M12 13c0-4 3-7.5 8.5-7.5 0 4.8-3.2 7.5-8.5 7.5Z" />
      <path d="M12 16.2c0-3-2.4-5.5-6.5-5.5 0 3.4 2.4 5.5 6.5 5.5Z" />
    </>
  ),
  rain: (
    <>
      <path d="M7.2 15.5a4.2 4.2 0 0 1 .6-8.36A6 6 0 0 1 19.4 9a3.3 3.3 0 0 1-.6 6.5H7.2Z" />
      <path d="M8.6 18.4 7.8 21" />
      <path d="M12.6 18.4l-.8 2.6" />
      <path d="M16.6 18.4l-.8 2.6" />
    </>
  ),
  sun: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6" />
    </>
  ),
  lock: (
    <>
      <rect x="4.5" y="10.5" width="15" height="10" rx="2.5" />
      <path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" />
      <path d="M12 14.5v2.5" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 1.8" />
    </>
  ),
  wifi: (
    <>
      <path d="M2.5 9a14 14 0 0 1 19 0" />
      <path d="M5.8 12.4a9.2 9.2 0 0 1 12.4 0" />
      <path d="M9 15.7a4.6 4.6 0 0 1 6 0" />
      <circle cx="12" cy="19" r="1" fill="currentColor" stroke="none" />
    </>
  ),
  wifiOff: (
    <>
      <path d="M3 3l18 18" />
      <path d="M8.6 15.9a4.9 4.9 0 0 1 6.8 0" />
      <path d="M5.2 12.4a9.6 9.6 0 0 1 3.2-2.1" />
      <path d="M14.9 10.3a9.6 9.6 0 0 1 3.9 2.1" />
      <path d="M2.2 9a14 14 0 0 1 4-2.7" />
      <path d="M10.5 5.4A14 14 0 0 1 21.8 9" />
      <circle cx="12" cy="19" r="1" fill="currentColor" stroke="none" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 11.5a8 8 0 0 0-14.4-4.3L4 9" />
      <path d="M4 4.5V9h4.5" />
      <path d="M4 12.5a8 8 0 0 0 14.4 4.3L20 15" />
      <path d="M20 19.5V15h-4.5" />
    </>
  ),
  play: <path d="M7 4.8v14.4l12-7.2Z" />,
  stop: <rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" stroke="none" />,
  leaf: (
    <>
      <path d="M4.5 19.5C4.5 10.8 9.6 4.8 20 4.8c0 9.2-5.2 14.7-13.7 14.7" />
      <path d="M4.5 19.5c2.2-5.2 6-9.2 11.5-11.5" />
    </>
  ),
  chart: (
    <>
      <path d="M4 4v16h16" />
      <path d="M7.5 15l3.5-4 3 2.5 5-6" />
    </>
  ),
  flask: (
    <>
      <path d="M9.5 3.5h5" />
      <path d="M10 3.5v5.8l-5.2 8.9a2 2 0 0 0 1.7 3h11a2 2 0 0 0 1.7-3L14 9.3V3.5" />
      <path d="M7.5 15h9" />
    </>
  ),
  alert: (
    <>
      <path d="M10.3 4.2 2.9 17a2 2 0 0 0 1.7 3h14.8a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0Z" />
      <path d="M12 9v4.2" />
      <path d="M12 16.6h.01" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 11v5" />
      <path d="M12 7.8h.01" />
    </>
  ),
  check: <path d="M4.5 12.5l4.7 4.7L19.5 6.8" />,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  chevronDown: <path d="M6 9l6 6 6-6" />,
  arrowRight: <path d="M5 12h14M13 6l6 6-6 6" />,
  sliders: (
    <>
      <path d="M4 7h9M18 7h2M4 17h2M11 17h9" />
      <circle cx="15.5" cy="7" r="2.3" />
      <circle cx="8.5" cy="17" r="2.3" />
    </>
  ),
  cloud: <path d="M7 18a4.5 4.5 0 0 1 .6-8.95A6 6 0 0 1 19.2 10 4 4 0 0 1 18.5 18H7Z" />,
}

interface IconProps extends Omit<SVGProps<SVGSVGElement>, 'name'> {
  name: IconName
  size?: number
}

export function Icon({ name, size = 20, ...rest }: IconProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {PATHS[name]}
    </svg>
  )
}
