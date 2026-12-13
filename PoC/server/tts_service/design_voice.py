"""
Gera a voz de referência da assistente a partir de uma descrição em texto
(Qwen3-TTS VoiceDesign). Roda uma vez; o resultado (voices/<nome>_ref.wav +
voices/<nome>_ref.txt) é usado pelo serviço de TTS para clonar a voz em runtime.

Uso:
    uv run python design_voice.py
    uv run python design_voice.py --instruct "..." --seed 7
    uv run python design_voice.py --candidates 4   # gera várias opções para escolher
    # voz de referência própria de um idioma (opcional; sem ela a voz em português é clonada no idioma)
    uv run python design_voice.py --name minnie_en --language English \
        --instruct "Young, high-pitched, sweet cartoon girl voice, cheerful and expressive." \
        --text "Hi! It's so good to see you. I'm your assistant, and I'm ready to help you with anything today."
"""
import argparse
import os
import shutil

import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULT_INSTRUCT = (
    "Voz feminina jovem de personagem de desenho animado, bem aguda e doce, "
    "alegre, carinhosa e muito expressiva, fala com sorriso na voz, ritmo animado, "
    "dicção clara, sotaque brasileiro."
)
DEFAULT_TEXT = (
    "Oi! Que bom te ver por aqui. Eu sou a sua assistente, e estou prontinha "
    "para te ajudar com o que você precisar hoje."
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--instruct", default=DEFAULT_INSTRUCT, help="Descrição da voz")
    parser.add_argument("--text", default=DEFAULT_TEXT, help="Frase de referência (10-15s de fala)")
    parser.add_argument("--name", default="minnie", help="Nome da voz (voices/<name>_ref.wav)")
    parser.add_argument("--candidates", type=int, default=1, help="Quantas variações gerar")
    parser.add_argument("--seed", type=int, default=None, help="Seed para reprodutibilidade")
    parser.add_argument("--model", default="Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign")
    parser.add_argument("--language", default="Portuguese", help="Portuguese | English | Spanish")
    args = parser.parse_args()

    voices_dir = os.path.join(HERE, "voices")
    os.makedirs(voices_dir, exist_ok=True)

    print(f"Carregando {args.model}...")
    model = Qwen3TTSModel.from_pretrained(args.model, device_map="cuda:0", dtype=torch.bfloat16)

    outputs = []
    for i in range(args.candidates):
        seed = (args.seed if args.seed is not None else 1234) + i
        torch.manual_seed(seed)
        wavs, sr = model.generate_voice_design(
            text=args.text, language=args.language, instruct=args.instruct
        )
        path = os.path.join(voices_dir, f"{args.name}_candidate_{i}.wav")
        sf.write(path, wavs[0], sr)
        outputs.append(path)
        print(f"[seed {seed}] {path} ({len(wavs[0]) / sr:.1f}s, {sr}Hz)")

    ref_wav = os.path.join(voices_dir, f"{args.name}_ref.wav")
    ref_txt = os.path.join(voices_dir, f"{args.name}_ref.txt")
    if args.candidates == 1:
        shutil.move(outputs[0], ref_wav)
        with open(ref_txt, "w", encoding="utf-8") as f:
            f.write(args.text)
        print(f"Voz salva em {ref_wav}")
    else:
        print(
            f"\nOuça os candidatos (aplay voices/{args.name}_candidate_N.wav) e promova o escolhido:\n"
            f"  mv voices/{args.name}_candidate_N.wav {ref_wav}\n"
            f"e salve a frase de referência em {ref_txt}:\n  {args.text}"
        )
        with open(ref_txt, "w", encoding="utf-8") as f:
            f.write(args.text)


if __name__ == "__main__":
    main()
