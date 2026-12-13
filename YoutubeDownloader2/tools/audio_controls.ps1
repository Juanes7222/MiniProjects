# Generate local speech-over-music controls. Requires Windows Sabina and Zira voices.
param([Parameter(Mandatory)][string] $Directory)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
New-Item -ItemType Directory -Force -Path $Directory | Out-Null
$lines = @{
    es = @("Microsoft Sabina Desktop", "En la playa escuchamos el sonido del mar. Las aves vuelan sobre las olas mientras los barcos vuelven al puerto. Por la tarde vamos a caminar juntos por la arena y a disfrutar de la luz del sol. ")
    en = @("Microsoft Zira Desktop", "At the beach we listen to the sound of the sea. Birds fly over the waves as the boats return to the port. In the afternoon we walk together on the sand and enjoy the sunlight. ")
}
$music = "aevalsrc=0.18*sin(2*PI*110*t)+0.11*sin(2*PI*220*t)+0.08*sin(2*PI*330*t)+0.12*sin(2*PI*55*t)*exp(-10*mod(t\,0.5))+0.08*sin(2*PI*(440+55*floor(mod(t\,2)*2))*t)*exp(-6*mod(t\,0.5)):s=44100:d=60"
& ffmpeg -nostdin -loglevel error -y -f lavfi -i $music -ac 2 "$Directory/instrumental.wav"
if ($LASTEXITCODE) {throw "Music control failed"}
foreach ($lang in $lines.Keys) {
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        $synth.SelectVoice($lines[$lang][0])
        $synth.SetOutputToWaveFile((Join-Path (Resolve-Path $Directory).Path "voice-$lang.wav"))
        $synth.Speak($lines[$lang][1] * 6)
    } finally { $synth.Dispose() }
    & ffmpeg -nostdin -loglevel error -y -i "$Directory/voice-$lang.wav" -i "$Directory/instrumental.wav" -filter_complex "[0:a]volume=2[a];[a][1:a]amix=inputs=2:duration=shortest:weights='1 0.45'" -ar 44100 -ac 2 "$Directory/$lang.wav"
    if ($LASTEXITCODE) {throw "Speech control failed"}
}
& ffmpeg -nostdin -loglevel error -y -t 30 -i "$Directory/es.wav" -t 30 -i "$Directory/en.wav" -filter_complex "[0:a][1:a]concat=n=2:v=0:a=1" "$Directory/mixed.wav"
if ($LASTEXITCODE) {throw "Mixed control failed"}
