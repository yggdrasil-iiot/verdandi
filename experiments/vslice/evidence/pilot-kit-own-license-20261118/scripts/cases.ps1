# Commands run from the work folder that holds step.ps1, the unpacked kit and pg\pilot.json (state_dir under the work
# folder; secrets_file of rehearsal 10, which check does not connect with).
$k = (Get-ChildItem -Directory -Filter 'verdandi-*-windows-amd64' | Select-Object -First 1).FullName
'### check with LICENSE.txt'
.\step.ps1 -Engine pg -Command check
Move-Item "$k\LICENSE.txt" "$k\LICENSE.txt.away"
'### check without LICENSE.txt'
.\step.ps1 -Engine pg -Command check
Move-Item "$k\LICENSE.txt.away" "$k\LICENSE.txt"
