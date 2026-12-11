The app loads the committed Markdown parser locally. Node is only necessary to refresh the bundle. From the project root in PowerShell:

~~~powershell
New-Item -ItemType Directory -Force .cache/markdown-build
Copy-Item scripts/markdown-vendor/* .cache/markdown-build/
$env:npm_config_cache = Join-Path (Get-Location) '.cache/npm'
Push-Location .cache/markdown-build
npm.cmd ci --ignore-scripts
npm.cmd run build
Pop-Location
~~~
