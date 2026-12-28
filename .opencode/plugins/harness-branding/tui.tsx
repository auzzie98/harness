import { Plugin } from "@opencode/plugin/tui"

export default Plugin.define({
  id: "harness.branding",
  setup(context) {
    const disposers: Array<() => void> = []

    context.ui.toast.show({
      title: "Harness",
      message: "Local multi-agent workspace ready",
      variant: "info",
      duration: 2800,
    })

    disposers.push(
      context.ui.slot({
        prepend: "home.footer",
        render: () => (
          <box flexDirection="row" gap={1}>
            <text fg={context.theme.hue.accent[200]}>&gt;_ HARNESS</text>
            <text fg={context.theme.text.muted}>
              · Local Multi-Agent Team (Chief of Staff / Prompter)
            </text>
          </box>
        ),
      }),
    )

    disposers.push(
      context.ui.slot({
        append: "home.footer.status",
        render: () => (
          <text fg={context.theme.hue.accent[300]}>◆ Harness</text>
        ),
      }),
    )

    disposers.push(
      context.ui.slot({
        prepend: "sidebar.footer",
        render: () => (
          <box flexDirection="row" gap={1}>
            <text fg={context.theme.hue.accent[200]}>&gt;_ Harness</text>
            <text fg={context.theme.text.muted}>local-first</text>
          </box>
        ),
      }),
    )

    return () => {
      for (const stop of disposers) {
        stop()
      }
    }
  },
})
