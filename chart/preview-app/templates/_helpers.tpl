{{- define "preview-app.name" -}}
{{- .Release.Name | trunc 53 | trimSuffix "-" -}}
{{- end -}}

{{- define "preview-app.labels" -}}
app.kubernetes.io/name: preview-app
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Values.env.gitSha | trunc 12 | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
preview/env: {{ .Values.env.name | quote }}
{{- end -}}

{{- define "preview-app.selectorLabels" -}}
app.kubernetes.io/name: preview-app
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/* "/pr-42" from "pr-42", "/pr-42/" or "/pr-42"; "" stays "". */}}
{{- define "preview-app.basePath" -}}
{{- $p := .Values.basePath | default "" | trimSuffix "/" -}}
{{- if and $p (not (hasPrefix "/" $p)) -}}{{- $p = printf "/%s" $p -}}{{- end -}}
{{- $p -}}
{{- end -}}
