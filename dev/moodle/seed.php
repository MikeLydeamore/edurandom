<?php
// Set up the local Moodle for testing edurandom: a course, a teacher and
// three students (password "moodle"), and settings that let Moodle talk to
// edurandom on localhost.
define('CLI_SCRIPT', true);
require('/var/www/html/config.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once($CFG->dirroot . '/user/lib.php');
require_once($CFG->libdir . '/enrollib.php');

// Development only: simple passwords, and allow requests to localhost
// (Moodle blocks those by default; it needs one to fetch edurandom's keys).
set_config('passwordpolicy', 0);
set_config('curlsecurityblockedhosts', '');
set_config('curlsecurityallowedport', '');
set_config('noreplyaddress', 'noreply@example.com');
set_config('noemailever', 1);

$course = create_course((object) [
    'fullname' => 'Statistics 101',
    'shortname' => 'STAT101',
    'category' => 1,
    'format' => 'topics',
    'numsections' => 3,
]);

$manual = enrol_get_plugin('manual');
$instance = $DB->get_record('enrol', ['courseid' => $course->id, 'enrol' => 'manual'], '*', MUST_EXIST);

$people = [
    'teacher' => ['Terry', 'Teacher', 'editingteacher'],
    'student1' => ['Sam', 'Student', 'student'],
    'student2' => ['Alex', 'Student', 'student'],
    'student3' => ['Jo', 'Student', 'student'],
];
foreach ($people as $username => [$first, $last, $roleshortname]) {
    $userid = user_create_user((object) [
        'username' => $username,
        'password' => 'moodle',
        'firstname' => $first,
        'lastname' => $last,
        'email' => "$username@example.com",
        'auth' => 'manual',
        'confirmed' => 1,
        'mnethostid' => $CFG->mnet_localhost_id,
    ], true, false);
    $role = $DB->get_record('role', ['shortname' => $roleshortname], '*', MUST_EXIST);
    $manual->enrol_user($instance, $userid, $role->id);
}

echo "Created course STAT101 with a teacher and three students.\n";
