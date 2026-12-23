"""Opt-in, pinned local retrieval model. Never download from a search request."""
import argparse
import hashlib
import os
from pathlib import Path
from urllib.request import urlopen

REVISION = '75c43b069aac4d136ba6bc1122f995fedcfd2781'
BASE = f'https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}/'
FILES = {
    'tokenizer.json': (439125, '48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26'),
    'onnx/model_quantized.onnx': (24010842, '15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc'),
}


RERANK_REVISION = '280bcc27a84e0b898c251e06fddb25171bd9b101'
RERANK_BASE = f'https://huggingface.co/Xenova/bge-reranker-base/resolve/{RERANK_REVISION}/'
RERANK_FILES = {
    'tokenizer.json': (17098079, '48564c5c7d3fa64d85d95e65414a542385f88b0f128fd8d4163fd7a57f2be05c'),
    'onnx/model_quantized.onnx': (279301077, 'dd98f3e67837d23210a6b7550c08cced4f61845b940ac45be3565840a10f3244'),
}


def rank_location():
    return Path(os.environ.get('QIYU_RERANK_DIR', Path(__file__).parent / '.models' / 'bge-reranker-base'))


def location():
    return Path(os.environ.get('QIYU_SEMANTIC_DIR', Path(__file__).parent / '.models' / 'bge-small-zh-v1.5'))


def validate(path, data, files=FILES):
    size, checksum = files[path]
    if len(data) != size or hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError(f'{path} 校验失败，请重新下载。')


def validate_local(directory, files):
    # Stream large weights instead of allocating another 280 MB while the ONNX session starts.
    for path, (size, digest) in files.items():
        local = directory / Path(path).name
        with local.open('rb') as model:
            if local.stat().st_size != size or hashlib.file_digest(model, 'sha256').hexdigest() != digest:
                raise ValueError(f'{path} 校验失败，请重新下载。')


def install(source=None, *, rerank=False):
    directory, files, base = ((rank_location(), RERANK_FILES, RERANK_BASE) if rerank else
                              (location(), FILES, BASE))
    directory.mkdir(parents=True, exist_ok=True)
    for path, (size, _) in files.items():
        dest = directory / Path(path).name
        if dest.exists():
            continue
        if source is not None:
            data = (source / dest.name).read_bytes()
        else:
            with urlopen(base + path + '?download=true', timeout=75) as response:
                data = response.read(size + 1)
        validate(path, data, files)
        with dest.open('xb') as stream:
            stream.write(data)
    validate_local(directory, files)
    print(('本地原文复核' if rerank else '本地语义') + '模型已校验。重启后端后生效。')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--from-dir', type=Path, help='使用已下载的两个模型文件')
    cli.add_argument('--rerank', action='store_true', help='仅安装可选的 BGE 原文复核模型')
    args = cli.parse_args()
    install(args.from_dir, rerank=args.rerank)
