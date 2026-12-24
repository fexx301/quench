# A chunked HTTP decoder, translated and settled on V4

On December 23, 2026, the live translator's Rust for picohttpparser's chunked decoder settled as job 5 on the [V4 contract](https://evm-testscan.dev.opentensor.ai/address/0x6b053b56c96517d084aD501354D75C7b25d5Ce01), Bittensor EVM testnet chain 945, subnet 692. No break was found.

[Signed job record](picohttpparser_chunked_v4_run3.json) · [The Rust](picohttpparser_chunked_v4_run3.rs) · [The C and its byte harness](../../examples/jobs/picohttpparser-chunked/job.c)

## What happened

- **Translation.** UID 1 used Claude Haiku 5.5 and returned 329 lines of safe Rust.
- **Checks.** The Rust passed 400 cases, 57 of them supplied examples. Validators 0 and 3 each rebuilt the result and voted to accept it.
- **Attack.** Breakers 2 and 5 each answered one signed request in the 30-block window. Neither found a mismatch in the paid Rust, and the final audit found none.
- **Settlement.** Eleven transactions, from posting to the last withdrawal.

| Item | Test TAO |
|---|---:|
| Fee | 0.03 |
| Translator, 70% of the fee | 0.021 |
| Translator's bond, returned | 0.01 |
| Breakers 2 and 5, each | 0.003 |
| Staked to the subnet | 0.003 |
| Gas for the eleven transactions | 0.01628939 |

Gas excludes the network fee for one 0.003 top-up of the customer wallet.

## What this does not show

- **One function, not the library.** The [complete Rust version](../../migrations/quench-http/README.md) of picohttpparser was written separately with Claude and was not a subnet job.
- **Quench ran every role.** The picohttpparser authors did not commission this.
- **The breakers' control was easy.** It is a [deliberately wrong program](../../examples/jobs/picohttpparser-chunked/control.rs) that always returns the same error. Catching it shows they answered, and says little about how hard they searched.
- **The coordinator had seen this Rust.** The same miner answered a free check before the job was funded.
- **It took three attempts.** Jobs 3 and 4 on this contract expired when the coordinating computer went offline. Their fees and bonds were refunded, at a cost of 0.01325747 test TAO in gas. Job 5 ran on a server.
- Surviving is evidence and not a proof that both programs always agree.

## Check it

```sh
python -m quench check-cert docs/jobs/picohttpparser_chunked_v4_run3.json --anchor
```

Omit `--anchor` to replay offline.

| Action | Block | Transaction |
|---|---:|---|
| Post | 8726581 | [0x81cc38396d…](https://evm-testscan.dev.opentensor.ai/tx/0x81cc38396dd05cbea30dff9d18f4043ea721e2626a0b8a5f975376ab3e41c697) |
| Bond | 8726584 | [0x4da58c7042…](https://evm-testscan.dev.opentensor.ai/tx/0x4da58c7042613718d176fcda98b8c93b87a08de67711160e27212e4faec2ef4c) |
| Disclose | 8726614 | [0xc0460f3d3f…](https://evm-testscan.dev.opentensor.ai/tx/0xc0460f3d3f536eca582306cca2f5f6d8f8d419b051d12a2ad6093f64eb8c2feb) |
| Accept, UID 0 | 8726646 | [0xfe42526c21…](https://evm-testscan.dev.opentensor.ai/tx/0xfe42526c21727ba8acb8e938ab555f1d2b1958479c1ca82e028eef0b7e6b1b51) |
| Accept, UID 3 | 8726647 | [0x61e341df33…](https://evm-testscan.dev.opentensor.ai/tx/0x61e341df3322a1d9cc9ca2cbfec67a2a395ea46ac28330b6e805d42d4a0ebede) |
| Coverage, UID 0 | 8726678 | [0xb81c1ba531…](https://evm-testscan.dev.opentensor.ai/tx/0xb81c1ba531cbe74a025da78cd2239669b01ea66752bc5bdc9e2e0b687c186b18) |
| Coverage, UID 3 | 8726679 | [0x732b81b4da…](https://evm-testscan.dev.opentensor.ai/tx/0x732b81b4da0762fb50f4a9bcf7bf8fa9e0b74c2310006d98033947116fadf177) |
| Close | 8726708 | [0x6a5ca04c75…](https://evm-testscan.dev.opentensor.ai/tx/0x6a5ca04c753959ea36aa193f8e87bec42caa20afca898c19ebf83e3560331b58) |
| Withdraw, UID 1 | 8726709 | [0xfc30b045db…](https://evm-testscan.dev.opentensor.ai/tx/0xfc30b045db167bca34193212ad0f162d9299f79d339faf46f3809146a0702630) |
| Withdraw, UID 2 | 8726710 | [0x68bde92468…](https://evm-testscan.dev.opentensor.ai/tx/0x68bde92468f94aeb6e86b56842824815a1aa5e047c3cc54e162faeccbf782a98) |
| Withdraw, UID 5 | 8726711 | [0x6f55b99307…](https://evm-testscan.dev.opentensor.ai/tx/0x6f55b993075dae14dd844f8fddb4f0346b167896e9b8e249e0558022973f6a66) |
