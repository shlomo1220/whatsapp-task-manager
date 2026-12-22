export function parseConfirmation(reply: string): { text: string; command: string } | null {
  const match = /^(האם [\s\S]*\?) לאישור כתוב: (אשר [a-f0-9]{6})\. לביטול כתוב: ביטול$/.exec(
    reply,
  )
  return match ? { text: `${match[1]} לביטול כתוב: ביטול`, command: match[2] } : null
}
