// Replace the sample content and running title before publication.
#let series = "Operations review"
#let ink = rgb("#18334b")
#let teal = rgb("#006b67")
#let mist = rgb("#e6f4f1")

#set page(
  paper: "a4",
  margin: (x: 24mm, y: 25mm),
  header: [
    #text(9pt, fill: teal, weight: "bold", upper(series))
    #v(3pt)
    #line(length: 100%, stroke: 0.6pt + teal)
  ],
  footer: context [
    #set text(size: 9pt, fill: ink)
    #series #h(1fr) #counter(page).display("1 / 1", both: true)
  ],
)
#set text(font: "Libertinus Serif", size: 11.5pt, fill: ink, lang: "en")
#set par(leading: 0.65em)
#show heading: set text(fill: teal)
#show heading.where(level: 1): set text(size: 17pt)
#set table(
  stroke: none,
  inset: 8pt,
  fill: (_, y) => if y == 0 { ink } else if calc.odd(y) { rgb("#f0f5f8") },
)
#show table.cell.where(y: 0): set text(fill: white, weight: "bold")
#let callout(title, body) = block(
  width: 100%, inset: 12pt, fill: mist, stroke: (left: 3pt + teal),
  breakable: false,
)[
  #text(fill: teal, weight: "bold")[#title] \
  #body
]

#v(8mm)
#text(30pt, weight: "bold")[Library hours pilot] \
#text(13pt, fill: teal)[Four-week summary · North branch]
#v(5mm)

= Evening attendance
The branch recorded 48 visits during the first two weeks of extended hours
and 72 during the next two. Staff counted visits at the door, so one reader
could account for several visits.

#table(
  columns: (2fr, 1fr, 1fr), align: (left, right, right),
  table.header([Period], [Evenings], [Visits]),
  [Weeks 1–2], [4], [48],
  [Weeks 3–4], [4], [72],
  [Total], [8], [120],
)

#callout[What changed?][Average attendance rose from 12 to 18 visits per evening.]

= Next steps
Record arrivals by hour for another month to see whether readers use the
last hour often enough to keep it staffed.
