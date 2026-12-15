# Redis CRC16 validator handoff

This trial uses the [Redis 7.2.4 CRC16 function](https://github.com/redis/redis/blob/7.2.4/src/crc16.c).
Quench added the byte-buffer adapter and examples. Redis has no operational role.
The output is a two-byte big-endian checksum. For ASCII 123456789 expect 31C3.
If output capacity is less than two bytes, expect return code −1 and no output.

## Before a live job

Verify the two input files from inside this directory.

```sh
shasum -a 256 -c SHA256SUMS
```

Confirm both hashes against the organizer's separate copy. Give miners only job.c.
The Quench checkout contains a local reference implementation. Keep it out of
the miner request and disclose its availability when interpreting the results.

The commands below are the legacy voting path on Bittensor testnet 692, EVM chain
945, quorum-2 v3 contract `0x3bFfFeC4Ed50104E5c32dD737220fa3CBAf018Bd`.
V4 is deployed and is the default for new jobs; a separate v4 voter follows
[external v4 voting](../../../docs/external-v4.md) instead. Coordinate the two validator operators, their UIDs and ownership,
a dedicated shared mailbox, the breaker payee, and the spending cap before posting.
Use matching Quench protocol versions. The driver defaults to a 0.03 test TAO
fee, 0.01 per bond, 60 break blocks and 20 audit blocks. Gas and any model
requests need separate accounting. A job ID is assigned only on posting.

After confirming the live job ID and the expected C hash, run the following
read-only command in an installed Quench environment. MATERIAL is the absolute
path to this unpacked directory, separate from MAILBOX.

```sh
quench escrow-watch --job "$JOB_ID" --material "$MATERIAL" \
  --mailbox "$MAILBOX" --breaker "$BREAKER_ADDRESS" --once
```

Check the observed proposal against the locally approved material. See
docs/independent-validation.md in the Quench checkout for operator-specific
voting instructions. Never send wallet material through the shared mailbox.
Retain all votes, failures, withdrawals, timings and the exact source revision.
Verify the completed v3 job record using `quench check-cert FILE --anchor`
and publish only the agreed public artifacts. This bundle is input material
and carries no settlement or independent-validation claim.
