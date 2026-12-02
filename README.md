# Tabletalk VI

A Vietnamese voice reservation desk with local speech recognition, interruptible audio and a SQLite booking tool. Ask for a table, speak over the host to change the time, then confirm the final party size and time. The interface is in English and the conversation is in Vietnamese.

![The reservation desk with a table for four at 19:00](preview.png)

## Try a reservation

Use Python 3.12. From this repository, create a virtual environment, install the dependencies and download the two public model packages once.

```sh
python -m venv .venv
# Linux or macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python models.py
python server.py
```

Open [the local desk](http://127.0.0.1:8765) in desktop Chrome and enable the microphone. Try **“Đặt bàn ngày mai lúc bảy giờ tối cho bốn người.”** While the host reads back the details, say **“Đổi sang tám giờ tối.”** Review the displayed transcript and slots. Say **“Xác nhận”** to save the reservation. You can also type any turn and interrupt with the button. Use headphones for the microphone demo.

The inventory holds 12 seats per hourly slot from 10:00 through 21:00, with one to eight guests per booking. Dates follow Vietnam time. Confirmation is explicit. Corrections in the same session update the same reservation reference. Capacity is checked inside a SQLite write transaction.

## Audio and dialogue

- A browser AudioWorklet sends 16 kHz mono PCM over a local WebSocket. An energy detector stops scheduled audio when a guest starts speaking. A generation number and interruption acknowledgement discard late audio.
- Vosk decodes partial and final text with a Vietnamese restaurant vocabulary. The default booking parser extracts the requested slots. An optional Ollama normalizer streams tokens for less structured utterances. Set `TABLETALK_MODEL` to an installed model and optionally set `OLLAMA_URL`. Model-normalized slot changes still require guest confirmation. The default mode uses no API key.
- The desk sends the host’s response one sentence at a time to a resident Piper voice and streams PCM to Web Audio. The UI shows planning time, synthesis time and, after a detected pause, time to first scheduled audio.

## Speech sources

The neural TTS implementation uses the [Open Home Foundation Piper engine](https://github.com/OHF-Voice/piper1-gpl) as a dependency. The Vietnamese VAIS1000 medium voice runs at 22,050 Hz. Its [model card](https://huggingface.co/rhasspy/piper-voices/blob/main/vi/vi_VN/vais1000/medium/MODEL_CARD) credits the VAIS-1000 corpus, lists the dataset's CC BY 4.0 license and describes its training lineage. Upstream distributes the Piper engine under GPL-3.0. The [Vosk model catalogue](https://alphacephei.com/vosk/models) supplies the small Vietnamese recognizer. The downloader checks SHA-256 for the original files. Model binaries download to the local machine.

## Listen and verify

[Listen to a real synthesized response](sample.wav) · [Inspect the measured audio trial](measurements.json)

```sh
python -m unittest -v
python measure.py --json measurements.json --sample sample.wav
```

The acoustic trial compares open-vocabulary and booking-vocabulary decoding on the same five synthesized guest inputs. It records the recognized text, the actual reply, Vosk compute time and Piper’s first-phrase latency. Speech recognition can confuse short dates and times. The chart in the browser reflects a single conversation on the user's device. The offline compute measurements exclude microphone endpointing, network transport and speaker output. Browser CI injects a synthetic waveform into the microphone path, checks that active audio is stopped, then changes the booking and verifies its confirmation.

Run `python replay_call.py` to send the three included 16 kHz WAV files at speaking speed through the actual WebSocket. Vosk decodes the request, the correction and the confirmation. The test requires audible PCM from Piper after each turn and asserts that SQLite stays empty until the final confirmation for four guests at 20:00. The [recorded replay](call-results.json) measures from the final input sample to first received reply audio. It uses synthetic speech and loopback transport, with speaker output outside the measurement. Concurrent-confirmation tests also require the seat inventory to reject a booking that would exceed capacity.
