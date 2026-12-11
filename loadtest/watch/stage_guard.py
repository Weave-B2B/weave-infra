#!/usr/bin/env python3
"""A·F 단계 감시: 유지 구간이 끝날 때마다 그 구간 전체로 판정하고, 깨졌으면 k6를 멈춘다.

설계: "p95 700ms·5xx 1% 중 하나가 깨지면 멈춘다", F는 dropped_iterations가 생겨도 멈춘다.
k6의 abortOnFail은 단계 초반 요청 몇 개만 보고 일찍 멈출 수 있어서, 구간이 끝난 뒤 구간 전체 값으로 판단한다.

사용법 (loadtest 폴더에서, k6 명령 앞에 붙인다):
  python3 watch/stage_guard.py --csv results/A.csv -- \
    caffeinate -i k6 run --out csv=results/A.csv scenario-a.js 2>&1 | tee results/A.log

- k6 출력은 그대로 지나간다. 감시 결과는 [감시]로 시작하는 줄로 찍힌다.
- 멈출 때는 Ctrl+C와 같은 신호(SIGINT)를 보내므로 그때까지의 k6 요약은 그대로 찍힌다.
- 판정 대상은 이름표가 p<순번>_<값>인 유지 구간뿐이다. 올리는 구간(ramp)과 앞부분(warmup)은 뺀다 (k6 요약과 같은 기준).
"""

import argparse
import csv
import math
import os
import signal
import subprocess
import sys
import time


def log(message):
    print(f"[감시] {message}", flush=True)


def p95(values):
    # k6와 같은 방식: 정렬 후 (n-1)*0.95 위치를 선형 보간
    ordered = sorted(values)
    rank = (len(ordered) - 1) * 0.95
    low, high = math.floor(rank), math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def stage_of(extra_tags):
    for part in (extra_tags or "").split("&"):
        if part.startswith("stage="):
            return part[len("stage="):]
    return ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True, help="k6 --out csv=와 같은 경로")
    parser.add_argument("--p95", type=float, default=700, help="이 값(ms)을 넘으면 깨짐. 설계: 700 이하")
    parser.add_argument("--error-rate", type=float, default=0.01, help="5xx 비율이 이 값을 넘으면 깨짐. 설계: 1%% 이하")
    parser.add_argument("--grace", type=int, default=20, help="구간이 끝난 뒤 늦게 들어오는 요청을 기다리는 초")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- 뒤에 k6 명령")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("-- 뒤에 k6 명령이 필요하다")

    if os.path.exists(args.csv):
        parser.error(f"결과 파일이 이미 존재합니다: {args.csv}")
    k6 = subprocess.Popen(command)
    log(f"시작: 기준 p95 ≤ {args.p95:g}ms, 5xx ≤ {args.error_rate:.0%}, 구간 끝난 뒤 {args.grace}초 기다렸다 판정")

    durations, errors = {}, {}        # 구간별 응답 시간, 5xx 여부
    ended_at = {}                     # 구간이 끝난(다른 이름표가 처음 나온) 시각
    judged, order = set(), []
    current, current_order, latest = None, -1, 0
    stopped_reason = None
    header, buffer, handle = None, "", None

    def judge(label):
        values, errs = durations.get(label, []), errors.get(label, [])
        if not values:
            return False
        value, rate = p95(values), (sum(errs) / len(errs) if errs else 0)
        broken = value > args.p95 or rate > args.error_rate
        log(f"{label}: p95 {value:.0f}ms, 5xx {rate:.2%}, 요청 {len(values)}건 → {'깨짐' if broken else '통과'}")
        return broken

    while True:
        running = k6.poll() is None
        if handle is None and os.path.exists(args.csv):
            handle = open(args.csv, encoding="utf-8")
        if handle is not None:
            buffer += handle.read()
            *lines, buffer = buffer.split("\n")
            for row in csv.reader(lines):
                if not row:
                    continue
                if header is None:
                    header = {name: index for index, name in enumerate(row)}
                    continue
                metric = row[header["metric_name"]]
                latest = max(latest, int(float(row[header["timestamp"]])))
                if metric == "dropped_iterations" and float(row[header["metric_value"]]) > 0 and not stopped_reason:
                    stopped_reason = "dropped_iterations 발생 (노트북이 정한 속도를 못 맞춤)"
                    continue
                if metric == "stage_marker":
                    label = stage_of(row[header["extra_tags"]])
                    marker_order = int(float(row[header["metric_value"]]))
                    if label and marker_order > current_order:
                        if current and current.startswith("p") and current not in ended_at:
                            ended_at[current] = latest
                        current, current_order = label, marker_order
                    continue
                if metric not in ("http_req_duration", "server_errors"):
                    continue
                label = stage_of(row[header["extra_tags"]])
                if not label:
                    continue
                if not label.startswith("p"):
                    continue
                if label not in order:
                    order.append(label)
                value = float(row[header["metric_value"]])
                if metric == "http_req_duration":
                    durations.setdefault(label, []).append(value)
                else:
                    errors.setdefault(label, []).append(value)

        # 끝난 구간 판정
        for label in order:
            if label in judged or label not in ended_at or latest < ended_at[label] + args.grace:
                continue
            judged.add(label)
            if judge(label) and not stopped_reason:
                stopped_reason = f"{label} 구간이 기준을 넘음 (이 앞 구간이 한계)"

        if stopped_reason and running:
            log(f"멈춤: {stopped_reason}")
            k6.send_signal(signal.SIGINT)
            k6.wait()
            break
        if not running:
            # 마지막 구간은 테스트가 끝나며 끝난다
            for label in order:
                if label not in judged:
                    judged.add(label)
                    judge(label)
            break
        time.sleep(2)

    passed = [label for label in order if label in judged]
    log(f"끝: 판정한 구간 {', '.join(passed) if passed else '없음'}" + (f" / 멈춘 이유: {stopped_reason}" if stopped_reason else ""))
    sys.exit(k6.returncode)


if __name__ == "__main__":
    main()
