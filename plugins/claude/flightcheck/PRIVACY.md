# FlightCheck onboarding plugin privacy notice

The onboarding plugin is a local Claude Code skill. The publisher operates no plugin data service. The plugin does not add telemetry, a network connector, persistent cross-session profiling, or a credential store.

When you explicitly invoke onboarding, Claude can inspect the target Git checkout and the installed CLI can read its configuration, which may contain names, file paths, local runtime settings, and other project data. Claude receives the context and tool results needed to answer the request under your Claude account's service terms and privacy controls. Avoid including credentials or unrelated personal or confidential data in prompts and support requests.

The local CLI may write private preview plans when you request setup or upgrade, and project files and installer state when you approve Apply. The project chooses its private evidence directory and workflow settings. Such data stays in the configured locations until its owner decides to retain, reconcile or remove it through the appropriate local workflow. Disabling or removing the plugin leaves that state intact. The plugin does not start development flights or send their evidence to a separate publisher service. The project's installed workflow can independently use its configured providers and authorized network operations when the owner chooses to do so.

For information about how Claude itself handles session content, see [Anthropic's privacy policy](https://www.anthropic.com/legal/privacy). For plugin questions use the [FlightCheck issue tracker](https://github.com/spring-labs-inc/FlightCheck/issues), omitting sensitive content. This notice describes the onboarding integration rather than the user's independently configured provider or client services.
