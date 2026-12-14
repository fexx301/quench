// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {QuenchEscrow, IUidLookup} from "../src/QuenchEscrow.sol";

contract MockMetagraph {
    mapping(uint16 => bool) public permit;
    function set(uint16 uid, bool p) external { permit[uid] = p; }
    function getValidatorStatus(uint16, uint16 uid) external view returns (bool) { return permit[uid]; }
    mapping(uint16 => bool) public inactive;
    mapping(uint16 => uint8) public role;
    mapping(uint16 => bytes32) public hotkey;

    function setMiner(uint16 uid, uint8 protocol, bool active, bytes32 key) external {
        role[uid] = protocol;
        inactive[uid] = !active;
        hotkey[uid] = key;
    }
    function getIsActive(uint16, uint16 uid) external view returns (bool) { return !inactive[uid]; }
    function getHotkey(uint16, uint16 uid) external view returns (bytes32) {
        if (role[uid] == 0 && permit[uid]) return bytes32(uint256(uid) + 1);
        return hotkey[uid];
    }
    function getAxon(uint16, uint16 uid) external view returns (uint64,uint32,uint128,uint16,uint8,uint8) {
        return (1, 0, 127, 8101, 4, role[uid]);
    }
}

contract MockUidLookup {
    mapping(address => uint16) public uidOf;
    mapping(address => bool) public has;
    function set(address a, uint16 uid) external { uidOf[a] = uid; has[a] = true; }
    function uidLookup(uint16, address a, uint16) external view returns (IUidLookup.LookupItem[] memory items) {
        if (!has[a]) return new IUidLookup.LookupItem[](0);
        items = new IUidLookup.LookupItem[](1);
        items[0] = IUidLookup.LookupItem(uidOf[a], 1);
    }
}

contract MockStaking {
    uint256 public total;
    function addStake(bytes32, uint256 amount, uint256) external payable { total += amount; }
}

/// Malicious contract that reverts whenever receiving ETH/TAO (tests push-payment DoS immunity).
contract RevertingTranslator {
    function bond(QuenchEscrow esc, uint256 jobId, bytes32 h) external payable returns (uint256) {
        return esc.bond{value: msg.value}(jobId, h);
    }
    receive() external payable { revert("no eth"); }
}

/// Malicious contract that attempts to re-enter close() or withdraw() on receiving payout.
contract ReentrantAttacker {
    QuenchEscrow public esc;
    uint256 public jobId;
    bool public tried;

    constructor(QuenchEscrow _esc) { esc = _esc; }

    function post(uint32 w, uint64 ttl) external payable returns (uint256) {
        jobId = esc.postJob{value: msg.value}(keccak256("c"), w, ttl);
        return jobId;
    }

    function bond(uint256 id, bytes32 h) external payable returns (uint256) {
        return esc.bond{value: msg.value}(id, h);
    }

    function attackClose() external { esc.close(jobId); }
    function attackWithdraw() external { esc.withdraw(); }

    receive() external payable {
        if (!tried) {
            tried = true;
            try esc.close(jobId) {} catch {}
            try esc.withdraw() {} catch {}
        }
    }
}

contract QuenchEscrowTest is Test {
    QuenchEscrow esc;
    address customer = address(0xC0);
    address translator = address(0x71);
    address other = address(0x72);
    address breaker = address(0xB0);
    address v0 = address(0xA0);
    address v3 = address(0xA3);
    address minerKey = address(0xA1);
    bytes witness = hex"7ff2f79bca0774de90dc";

    function setUp() public {
        vm.etch(address(0x802), address(new MockMetagraph()).code);
        vm.etch(address(0x806), address(new MockUidLookup()).code);
        vm.etch(address(0x805), address(new MockStaking()).code);
        MockMetagraph(address(0x802)).set(0, true);    // UIDs 0 and 3 hold validator permits
        MockMetagraph(address(0x802)).set(3, true);
        MockMetagraph(address(0x802)).set(1, false);   // UID 1 is a miner
        MockUidLookup(address(0x806)).set(v0, 0);
        MockUidLookup(address(0x806)).set(v3, 3);
        MockUidLookup(address(0x806)).set(minerKey, 1);
        esc = new QuenchEscrow(692, 0.01 ether, bytes32(uint256(1)), 1);
        vm.deal(customer, 10 ether);
        vm.deal(translator, 5 ether);
        vm.deal(other, 5 ether);
    }

    function _job(QuenchEscrow e) internal returns (uint256 id) {
        vm.prank(customer);
        id = e.postJob{value: 1 ether}(keccak256("c"), 10, 1000);
    }

    function _bond(QuenchEscrow e, address who, uint256 id) internal returns (uint256) {
        bytes32 h = keccak256(abi.encode(who, block.number, e.bondCount(id)));
        vm.prank(who);
        return e.bond{value: 0.1 ether}(id, h);
    }

    function _withdraw(QuenchEscrow e, address who) internal returns (uint256 gained) {
        uint256 before = who.balance;
        vm.prank(who);
        e.withdraw();
        return who.balance - before;
    }

    function test_killPaysBreakerAndPutsWitnessOnChain() public {
        uint256 id = _job(esc);
        uint256 idx = _bond(esc, translator, id);
        vm.prank(v0);
        esc.accept(id, idx);
        vm.expectEmit(true, false, false, true);
        emit QuenchEscrow.Killed(id, idx, breaker, witness, 0);
        vm.prank(v0);
        esc.kill(id, idx, breaker, witness, 0);
        assertEq(esc.claimable(breaker), 0.1 ether);
        assertEq(_withdraw(esc, breaker), 0.1 ether);
        assertEq(esc.claimable(breaker), 0);
    }

    function test_quorumOfTwo() public {
        QuenchEscrow e2 = new QuenchEscrow(692, 0.01 ether, bytes32(uint256(1)), 2);
        uint256 id = _job(e2);
        uint256 idx = _bond(e2, translator, id);
        vm.prank(v0);
        e2.accept(id, idx);
        (,,,, QuenchEscrow.State s) = e2.bonds(id, idx);
        assertEq(uint8(s), uint8(QuenchEscrow.State.Bonded)); // one vote is not enough
        vm.prank(v0);
        e2.accept(id, idx); // the same validator voting twice still counts once
        (,,,, s) = e2.bonds(id, idx);
        assertEq(uint8(s), uint8(QuenchEscrow.State.Bonded));
        vm.prank(v3);
        e2.accept(id, idx);
        (,,,, s) = e2.bonds(id, idx);
        assertEq(uint8(s), uint8(QuenchEscrow.State.Accepted));
        vm.prank(v0); // a lone validator can't take the bond either
        e2.kill(id, idx, breaker, witness, 0);
        assertEq(e2.claimable(breaker), 0);
        vm.prank(v3);
        e2.kill(id, idx, breaker, witness, 0);
        assertEq(e2.claimable(breaker), 0.1 ether);
        assertEq(_withdraw(e2, breaker), 0.1 ether);
    }

    function test_quorumVotesMustMatchTheSameWitnessAndBreaker() public {
        QuenchEscrow e2 = new QuenchEscrow(692, 0.01 ether, bytes32(uint256(1)), 2);
        uint256 id = _job(e2);
        uint256 idx = _bond(e2, translator, id);
        vm.prank(v0); e2.accept(id, idx);
        vm.prank(v3); e2.accept(id, idx);
        vm.prank(v0); e2.kill(id, idx, breaker, witness, 0);
        vm.prank(v3); e2.kill(id, idx, address(0xBAD), witness, 0); // different payee: separate action
        assertEq(e2.claimable(breaker), 0);
        assertEq(e2.claimable(address(0xBAD)), 0);
    }

    function test_onChainWitnessClaimResolvesQuorumSplit() public {
        QuenchEscrow e2 = new QuenchEscrow(692, 0.01 ether, bytes32(uint256(1)), 2);
        uint256 id = _job(e2);
        uint256 idx = _bond(e2, translator, id);
        vm.prank(v0); e2.accept(id, idx);
        vm.prank(v3); e2.accept(id, idx);
        // Breaker posts witness on chain; all validators attest the canonical claimId 0.
        vm.prank(breaker);
        uint256 claimId = e2.submitWitness(id, idx, witness, 64);
        assertEq(claimId, 0);
        vm.prank(v0); e2.attestKill(id, idx, claimId, witness);
        assertEq(e2.claimable(breaker), 0);
        vm.prank(v3); e2.attestKill(id, idx, claimId, witness);
        assertEq(e2.claimable(breaker), 0.1 ether);
        assertEq(_withdraw(e2, breaker), 0.1 ether);
    }

    function test_closeSplitsFeeAmongSurvivorsAndStakesBuyback() public {
        uint256 id = _job(esc);
        uint256 a = _bond(esc, translator, id);
        uint256 b = _bond(esc, other, id);
        vm.startPrank(v0);
        esc.accept(id, a);
        esc.accept(id, b);
        vm.stopPrank();
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        esc.close(id);
        vm.roll(block.number + 10);
        esc.close(id);
        assertEq(_withdraw(esc, translator), 0.1 ether + 0.45 ether);
        assertEq(_withdraw(esc, other), 0.1 ether + 0.45 ether);
        assertEq(MockStaking(address(0x805)).total(), 0.1 ether / 1e9);
    }

    function test_dustRemainderCreditedToCustomerNotStranded() public {
        // 3 survivors with 1 wei remainder + non-rao fee: zero wei stranded
        vm.prank(customer);
        uint256 id = esc.postJob{value: 1 ether + 7}(keccak256("c"), 10, 1000);
        address t3 = address(0x73);
        vm.deal(t3, 1 ether);
        uint256 a = _bond(esc, translator, id);
        uint256 b = _bond(esc, other, id);
        uint256 c = _bond(esc, t3, id);
        vm.startPrank(v0);
        esc.accept(id, a);
        esc.accept(id, b);
        esc.accept(id, c);
        vm.stopPrank();
        vm.roll(block.number + 10);
        esc.close(id);
        uint256 stakedWei = MockStaking(address(0x805)).total() * 1e9;
        uint256 accounted = stakedWei + esc.claimable(translator) + esc.claimable(other) + esc.claimable(t3) + esc.claimable(customer);
        assertEq(accounted, 1 ether + 7 + 0.3 ether);
    }

    function test_auditWindowAndAuditKillBurnTheBond() public {
        vm.prank(customer);
        uint256 id = esc.postJobWithAudit{value: 1 ether}(keccak256("c"), 10, 5, 1000);
        uint256 idx = _bond(esc, translator, id);
        vm.prank(v0); esc.accept(id, idx);
        // After break window (10 blocks), breaker kill is closed, close() is still blocked by auditWindow,
        // and validator auditKill succeeds!
        vm.roll(block.number + 10);
        vm.prank(v0);
        vm.expectRevert(QuenchEscrow.WindowClosed.selector);
        esc.kill(id, idx, breaker, witness, 0);
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        esc.close(id);
        uint256 burnedBefore = esc.BURN().balance;
        vm.prank(v0);
        esc.auditKill(id, idx, witness, 64);
        assertEq(esc.claimable(breaker), 0);
        assertEq(esc.claimable(customer), 0);
        assertEq(esc.BURN().balance - burnedBefore, 0.1 ether);
        vm.roll(block.number + 5);
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        esc.close(id);  // no survivor and the job hasn't expired: the fee waits for the deadline
        vm.roll(block.number + 1000);
        esc.close(id);
        assertEq(esc.claimable(customer), 1 ether);  // the fee comes back; the burned bond doesn't
    }

    function test_witnessClaimNamesItsSenderAndJunkClaimsCantCrowdItOut() public {
        uint256 id = _job(esc);
        uint256 idx = _bond(esc, translator, id);
        vm.prank(v0); esc.accept(id, idx);
        for (uint256 i = 0; i < 40; i++) {  // more than any fixed cap
            vm.prank(address(0xBAD)); esc.submitWitness(id, idx, hex"00", 1);
        }
        vm.prank(breaker);
        uint256 claimId = esc.submitWitness(id, idx, witness, 64);
        (address who,,) = esc.claims(id, idx, claimId);
        assertEq(who, breaker);
        (address junk,,) = esc.claims(id, idx, 0);
        assertEq(junk, address(0xBAD));  // a copier can only name itself; validators attest the protocol's winner
        vm.prank(v0); esc.attestKill(id, idx, claimId, witness);
        assertEq(_withdraw(esc, breaker), 0.1 ether);
    }

    function test_revertingTranslatorCannotBrickClose() public {
        uint256 id = _job(esc);
        RevertingTranslator evil = new RevertingTranslator();
        vm.deal(address(evil), 1 ether);
        uint256 bad = evil.bond{value: 0.1 ether}(esc, id, keccak256("evil"));
        uint256 good = _bond(esc, translator, id);
        vm.prank(v0); esc.accept(id, bad);
        vm.prank(v0); esc.accept(id, good);
        vm.roll(block.number + 10);
        // Even though `evil` reverts on ETH receipt, close() succeeds and honest translator withdraws!
        esc.close(id);
        assertEq(_withdraw(esc, translator), 0.1 ether + 0.45 ether);
        assertEq(esc.claimable(address(evil)), 0.1 ether + 0.45 ether);
    }

    function test_reentrancyCannotDrainOtherJobs() public {
        // Victim posts a 5 ether job held in escrow
        vm.prank(customer);
        esc.postJob{value: 5 ether}(keccak256("victim"), 100, 10000);
        // Attacker tries the v2 close() reentrancy drain with Bond 0 (unreviewed) + Bond 1 (accepted)
        ReentrantAttacker atk = new ReentrantAttacker(esc);
        vm.deal(address(atk), 3 ether);
        uint256 id = atk.post{value: 1 ether}(10, 20);
        atk.bond{value: 0.1 ether}(id, keccak256("b0")); // unreviewed
        uint256 b1 = atk.bond{value: 0.1 ether}(id, keccak256("b1"));
        vm.prank(v0); esc.accept(id, b1);
        vm.roll(block.number + 25); // expired AND window closed
        atk.attackClose();
        // Total claimable for attacker is strictly its own 0.2 bonds + 0.9 fee (never victim's 5 ether!)
        assertEq(esc.claimable(address(atk)), 0.2 ether + 0.9 ether);
        uint256 before = address(atk).balance;
        atk.attackWithdraw();
        assertEq(address(atk).balance - before, 1.1 ether);
        // Victim's 5 ether + 0.1 buyback remain untouched in escrow balance
        assertEq(address(esc).balance, 5 ether + 0.1 ether);
    }

    function test_rejectedBondsFreeSlotsPreventingSlotStuffingDoS() public {
        uint256 id = _job(esc);
        for (uint256 i = 0; i < esc.MAX_BONDS(); i++) {
            uint256 junk = _bond(esc, other, id);
            vm.prank(v0);
            esc.reject(id, junk);
        }
        assertEq(esc.activeBonds(id), 0);
        // Honest translator can still bond despite 16 prior rejected junk bonds!
        uint256 honest = _bond(esc, translator, id);
        assertEq(honest, esc.MAX_BONDS());
        assertEq(esc.activeBonds(id), 1);
    }

    function test_invalidParamsRevert() public {
        vm.startPrank(customer);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        esc.postJob{value: 1 ether}(keccak256("c"), 0, 1000);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        esc.postJob{value: 1 ether}(keccak256("c"), 10, 0);
        vm.expectRevert(QuenchEscrow.InvalidParams.selector);
        esc.postJob{value: 1 ether}(bytes32(0), 10, 1000);
        vm.stopPrank();
    }

    function test_onlyPermittedValidatorsAttest() public {
        uint256 id = _job(esc);
        uint256 idx = _bond(esc, translator, id);
        vm.prank(minerKey);
        vm.expectRevert(QuenchEscrow.NotAValidator.selector);
        esc.accept(id, idx);
        vm.prank(breaker);
        vm.expectRevert(QuenchEscrow.NotAValidator.selector);
        esc.accept(id, idx);
    }

    function test_noKillAfterWindowAndRejectPaysCustomer() public {
        uint256 id = _job(esc);
        uint256 idx = _bond(esc, translator, id);
        vm.prank(v0);
        esc.accept(id, idx);
        vm.roll(block.number + 10);
        vm.prank(v0);
        vm.expectRevert(QuenchEscrow.WindowClosed.selector);
        esc.kill(id, idx, breaker, witness, 0);
        uint256 junk = _bond(esc, other, id);
        vm.prank(v0);
        esc.reject(id, junk);
        assertEq(_withdraw(esc, customer), 0.1 ether);
    }

    function test_noSurvivorRefundsCustomerAfterDeadlineAndReturnsUnreviewedBonds() public {
        uint256 id = _job(esc);
        vm.prank(translator);
        vm.expectRevert(QuenchEscrow.BondTooSmall.selector);
        esc.bond{value: 0.001 ether}(id, keccak256("cheap"));
        uint256 idx = _bond(esc, translator, id); // never reviewed
        vm.expectRevert(QuenchEscrow.WindowOpen.selector);
        esc.close(id);
        vm.roll(block.number + 1000);
        esc.close(id);
        assertEq(_withdraw(esc, customer), 1 ether);
        assertEq(_withdraw(esc, translator), 0.1 ether);
        idx;
    }
}
