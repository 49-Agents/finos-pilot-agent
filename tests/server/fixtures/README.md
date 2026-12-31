# Recorded fixtures

These tables list the recorded fixtures and the fields the tests check.

| Fixture in `requests/` | Keys |
|---|---|
| `first-turn` | `headers.x-trace-id` `body.widgets.extra` `body.widgets.secondary` `body.tools` `body.skills_catalog` `body.plugin_artifacts` |
| `on-dashboard` | `body.workspace_state.current_dashboard_uuid` `body.workspace_state.current_dashboard_info` |
| `widget-picked` | `body.widgets.primary` `body.widgets.secondary` |
| `function-result` | `body.messages` `headers.x-trace-id` |
| `after-artifacts` | `body.messages` `body.context` |
| `after-reload` | `body.messages` `body.workspace_options` |
| `after-reload-closed-bubble` | `body.messages` |
| `after-stop` | `body.messages` |
| `after-silent-stop` | `body.messages` |
| `after-hidden-rows` | `body.messages` |
| `resend-after-reload` | `body.messages` `headers.x-trace-id` |
| `resend-after-tool-result` | `body.messages` `headers.x-trace-id` |
| `plugin-widgets` | `body.widgets.secondary.0.widget_type` `body.widgets.secondary.1.widget_type` `body.plugin_artifacts` |

| Tool | Parameters | Fixtures in `results/workspace/` | Keys |
|---|---|---|---|
| `get_workspace_snapshot` | none | `get_workspace_snapshot--empty-dashboard` `get_workspace_snapshot--with-tabs` | `access.user_type` `dashboards` `dashboard_composition` |
| `list_available_widgets` | `origin` `backend_id` | `list_available_widgets--all` `list_available_widgets--workspace-origin` | `widgets` |
| `get_widget_schema` | `origin*` `widget_id*` | `get_widget_schema--endpoint-param` `get_widget_schema--dependent-param` | `widget.params` `widget.data_args_schema` `widget.ui_args_schema` |
| `get_params_options` | `origin*` `widget_id*` `param_name*` `data_args` | `get_params_options--static` `get_params_options--dependent` `get_params_options--unknown-param` | `0.items.0.content\|0.error_type` |
| `get_widget_data` | `origin*` `widget_id*` `data_args` `widget_uuid` | `get_widget_data--rows` `get_widget_data--markdown` `get_widget_data--pdf` `get_widget_data--unknown-widget` `get_widget_data--unknown-param` `get_widget_data--uploaded-file` | `0.items.0.content\|0.error_type` |
| `create_widget` | `origin*` `widget_id*` `dashboard_id` `data_args` `ui_args` `dry_run` | `create_widget--dry-run` `create_widget--dry-run-invalid` `create_widget--added` `create_widget--into-tab` `create_widget--unknown-widget` `create_widget--unknown-dashboard` | `dashboard_id` `effective_params` `widget_uuid\|valid` |
| `read_widget` | `widget_uuid` `widget_id` `dashboard_id` | `read_widget--html` `read_widget--markdown` | `widget_uuid` `widget.data_args` `widget.data` |
| `update_widget` | `widget_uuid` `widget_id` `dashboard_id` `data_args` `ui_args` `dry_run` | `update_widget--dry-run` `update_widget--changed` `update_widget--nothing-to-change` | `widget_uuid` `effective_params` |
| `update_widget_layout` | `x*` `y*` `w*` `h*` `widget_uuid` `widget_id` `dashboard_id` `tab_id` `min_w` `min_h` `max_w` `max_h` | `update_widget_layout--moved` `update_widget_layout--to-tab` `update_widget_layout--unknown-widget` | `widget_uuid` `settled_layout.layout` |
| `delete_widget` | `widget_uuid` `widget_id` `dashboard_id` | `delete_widget--removed` `delete_widget--already-gone` | `widget_uuid` |
| `manage_dashboard` | `operation*` `dashboard_id` `name` `activate` | `manage_dashboard--create` `manage_dashboard--read-empty` `manage_dashboard--read-tabs` `manage_dashboard--rename` | `dashboard_id` |
| `manage_navigation_bar` | `operation*` `dashboard_id` `tabs` `rename_map` | `manage_navigation_bar--no-bar-yet` `manage_navigation_bar--create` `manage_navigation_bar--add` `manage_navigation_bar--rename` `manage_navigation_bar--rename-by-id-refused` `manage_navigation_bar--remove` `manage_navigation_bar--remove-unknown` | `results.0.tabs` |
| `navigate_workspace` | `operation*` `dashboard_id` `tab_id` | `navigate_workspace--tab` `navigate_workspace--dashboard` `navigate_workspace--unknown-dashboard` | `dashboard_id` |
| `add_generative_widget` | `widget_type*` `dashboard_id` `data` `name` `description` `inner_tab` | `add_generative_widget--note` `add_generative_widget--html` `add_generative_widget--wrong-type` | `widget_uuid` |
| `list_skills` | `query` | `list_skills--all` | `skills` |
| `save_skill` | `slug*` `description` `content` | `save_skill--added` `save_skill--edited` `save_skill--unchanged` `save_skill--bad-slug` | `skill.slug` `change` |
| `get_skill_content` | `slug*` `reason` | `get_skill_content--own` `get_skill_content--missing` | `skill.contentMarkdown` |
| `delete_skills` | `slugs*` | `delete_skills--some-refused` | `removed` `refused` |
| `save_prompt` | `prompt*` `prompt_id` `widgets` | `save_prompt--added` `save_prompt--edited` | `prompt.id` `change` |
| `list_prompts` | `query` | `list_prompts--query` `list_prompts--empty` | `prompts` |
| `delete_prompts` | `prompt_ids*` | `delete_prompts--some-refused` | `removed` `refused` |
| `manage_backends` | `operation*` `backend_id` `name` `url` `endpoint_headers` `validate_widgets` | `manage_backends--list` | `backends` |
| `manage_apps` | `operation*` `backend_id` `app_name` `template_id` `dashboard_name` `activate` | `manage_apps--list` | `apps` |
| `list_mcp_servers` | `query` | `list_mcp_servers--all` | `servers` |
Not run: `save_mcp_server`, `remove_mcp_servers`.

| Function | Parameters | Fixtures in `results/native/` | Keys |
|---|---|---|---|
| `get_widget_data` | `data_sources*`: [{origin, id, input_args, widget_uuid?}] | `get_widget_data--three-sources` `get_widget_data--markdown-pdf-error` `get_widget_data--uploaded-file` | `0.items.0.content\|0.error_type` |
| `get_extra_widget_data` | `data_sources*` | `get_extra_widget_data--unknown-param` | `0.items.0.content\|0.error_type` |
| `get_params_options` | `param_options_queries*`: [{origin, id, param, options_endpoint_input_args}] | `get_params_options--three-queries` | `0.items.0.content\|0.error_type` |
| `add_widget_to_dashboard` | `data_sources*`: [{origin, id, input_args}] | `add_widget_to_dashboard--two-added-one-unknown` | `0.status` `0.message` |
| `update_widget_in_dashboard` | `data_sources*`: [{widget_uuid, origin, id, input_args}] | `update_widget_in_dashboard--changed` | `0.status` `0.message` |
| `add_generative_widget` | `widget_type*` `data*` `name*` `description*` `inner_tab` | `add_generative_widget--note` | `0.status` `0.widget_uuid` |
| `manage_navigation_bar` | `operation*` `tabs` `rename_map` | `manage_navigation_bar--add` `manage_navigation_bar--rename` `manage_navigation_bar--remove` `manage_navigation_bar--rename-unmatched` | `0.status` `0.message` |
| `get_skill_content` | `slug*` | `get_skill_content--found` `get_skill_content--missing` | `0.status` `0.data.skill.contentMarkdown\|0.message` |
| `save_skill` | `name` `instructions` | `save_skill--unavailable` | `0.status` `0.message` |

| Tool | Parameters | Fixtures in `results/agent-tools/` | Keys |
|---|---|---|---|
| `list_documents` | none | `list_documents--refused` | `0` |
| `fetch_webpage` | `url*` | `fetch_webpage--refused` `fetch_webpage--prefixed-name` | `0` |
| `zz_no_such_tool` | none | `unknown_tool--error` | `error_type` `content` |
| `zz_server_tool` | none | `unknown_server--error` | `error_type` `content` |

| Tool | Parameters | Fixtures in `results/workspace/` | Keys |
|---|---|---|---|
| `list_available_widgets` | `origin` | `list_available_widgets--plugin-type` | `widgets.0.widget_type` |
| `get_widget_data` | `origin` `widget_id` | `get_widget_data--plugin-backend-no-dashboard` | `0.items.0.content` |
| `get_widget_data` | `origin` `widget_id` `widget_uuid` | `get_widget_data--plugin-backend-closed` | `0.items.0.content` |
| `read_widget` | `widget_uuid` `dashboard_id` | `read_widget--plugin-backend-open` | `widget.data` |
| `read_widget` | `widget_uuid` `dashboard_id` | `read_widget--plugin-backend-closed` | `widget.origin` `!widget.data` |
| `get_widget_data` | `origin` `widget_id` `widget_uuid` | `get_widget_data--plugin-artifact-open` `get_widget_data--plugin-artifact-other-tab` | `0.items.0.content` |
| `get_widget_data` | `origin` `widget_id` `widget_uuid` | `get_widget_data--plugin-artifact-closed` | `0.error_type` |
| `read_widget` | `widget_uuid` `dashboard_id` | `read_widget--plugin-artifact-closed` | `widget.data.rows` |

| Function | Parameters | Fixtures in `results/native/` | Keys |
|---|---|---|---|
| `get_widget_data` | `data_sources` | `get_widget_data--plugin-backend-closed` | `0.items.0.content` |
| `get_widget_data` | `data_sources` | `get_widget_data--plugin-artifact-open` | `0.items.0.content` |
| `get_widget_data` | `data_sources` | `get_widget_data--plugin-artifact-closed` | `0.error_type` |
| `get_widget_data` | `data_sources` | `get_widget_data--plugin-chat-artifact` | `0.items.0.content` |

| Function | Parameters | Fixtures in `results/native/` | Keys |
|---|---|---|---|
| `get_widget_data` | `data_sources` | `get_widget_data--kit-table-open` `get_widget_data--kit-table-sorted` | `0.items.0.content` |
| `get_widget_data` | `data_sources` | `get_widget_data--kit-table-filtered` `get_widget_data--kit-table-filtered-no-args` `get_widget_data--kit-table-filtered-other-args` | `0.items.0.content` |
| `get_widget_data` | `data_sources` | `get_widget_data--kit-table-filtered-no-uuid` | `0.items.0.content` |
| `get_widget_data` | `data_sources` | `get_widget_data--kit-table-long-scrolled` | `0.items.0.content` |

| Fixture in `behaviour/` | Keys |
|---|---|
| `kit-table-reads` | `reads.0.rows_on_screen` `reads.0.rows_read` `reads.0.endpoint_asked` |

| Fixture in `upload/` | Keys |
|---|---|
| `upload` | `headers.x-trace-id` `files` `answer` |
| `next-request` | `body.widgets.primary` `body.messages` |

| Fixture in `behaviour/` | Keys |
|---|---|
| `show` | `sent_events` `stored_messages` `stored_context` |
| `plugin-artifact` | `sent_events.1.1.plugin` `sent_events.1.1.data.rows` `sent_events.1.1.add_to_dashboard` |
| `cuts` | `reload_while_streaming.server_noticed_after_seconds` `stop_while_streaming.server_stream.how` `stop_while_silent.server_stream.silent` |
| `stream-display` | `bytes_arrived` `words_on_screen` |
| `identity` | `request_headers` `identity_token_shape.claim_names` `x_trace_id_per_chat` |

| Function | Parameters | Fixtures in `results/native/` | Keys |
|---|---|---|---|
| `get_widget_data` | `data_sources` | `get_widget_data--plain-user` | `0.error_type` `1.items.0.content` |
| `get_params_options` | `param_options_queries` | `get_params_options--plain-user` | `0.error_type` |
| `add_widget_to_dashboard` | `data_sources` | `add_widget_to_dashboard--plain-user` | `0.message` `1.status` |
| `add_generative_widget` | `widget_type` `data` `name` `description` | `add_generative_widget--plain-user` | `0.widget_uuid` |
| `update_widget_in_dashboard` | `data_sources` | `update_widget_in_dashboard--plain-user` | `0.status` `0.message` |

| Tool | Parameters | Fixtures in `results/workspace/` | Keys |
|---|---|---|---|
| `get_workspace_snapshot` | none | `get_workspace_snapshot--plain-user` | `access.user_type` `access.may_add_connections` |
| `list_available_widgets` | none | `list_available_widgets--plain-user` | `widgets.1.widget_id` |
| `create_widget` | `dashboard_id` `origin` `widget_id` | `create_widget--plain-user` | `widget_uuid` |
| `manage_backends` | `operation` | `manage_backends--plain-user-refused` | `backends` |
| `save_skill` | `slug` `description` `content` | `save_skill--plain-user-refused` | `skill` |

| Fixture in `requests/` | Keys |
|---|---|
| `plain-user-first-turn` | `headers.authorization` `!headers.x-workspace-identity` `body.tools` `body.workspace_options` `!body.workspace_options.mcp-tools` |

| Fixture in `behaviour/` | Keys |
|---|---|
| `plain-user-agent` | `agents_page.add_agent_buttons` `api.1.status` `asked_of_the_default_agent` |

| Function | Parameters | Fixtures in `results/native/` | Keys |
|---|---|---|---|
| `get_widget_data` | `data_sources` | `get_widget_data--plain-user-granted` | `0.items.0.content` `1.error_type` |
